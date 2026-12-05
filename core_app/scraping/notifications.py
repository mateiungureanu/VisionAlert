from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

from django.conf import settings
from django.core.mail import get_connection, send_mail
from django.db.models import Count, Q
from django.utils import timezone

from core_app.models import BrandSubscription, KeywordAlert, Offer, OfferReport
from core_app.scraping.context_analysis import (
    FALSE_OFFER_REPORT_THRESHOLD,
    build_user_feedback_profile,
    is_offer_filtered_by_feedback,
    is_promotional_context,
    keyword_matches_offer,
)

logger = logging.getLogger("core_app.scraping.pipeline")


@dataclass(frozen=True)
class OfferChange:
    brand_id: int
    brand_name: str
    offer_id: int
    change_type: Literal["new", "improved"]
    categories: tuple[tuple[int, str], ...]


@dataclass
class _CategorySummary:
    name: str
    new_offer_ids: set[int] = field(default_factory=set)
    improved_offer_ids: set[int] = field(default_factory=set)


@dataclass
class _BrandSummary:
    name: str
    new_offer_ids: set[int] = field(default_factory=set)
    improved_offer_ids: set[int] = field(default_factory=set)
    categories: dict[int | None, _CategorySummary] = field(default_factory=dict)


@dataclass(frozen=True)
class _KeywordMatch:
    keyword: str
    brand_name: str
    offer_title: str


def send_offer_summaries(
    changes: list[OfferChange],
    email_backend: str | None = None,
) -> int:
    if not changes:
        logger.info(
            "No new or improved offers detected; no summary emails to send"
        )
        return 0

    offers_by_id = {
        offer.pk: offer
        for offer in Offer.objects.filter(
            pk__in=[change.offer_id for change in changes]
        )
    }
    flagged_offer_ids = set(
        OfferReport.objects.filter(
            reason__in=[
                OfferReport.Reason.FALSE_OFFER,
                OfferReport.Reason.EXPIRED,
            ]
        )
        .values("offer_id")
        .annotate(report_count=Count("id"))
        .filter(report_count__gte=FALSE_OFFER_REPORT_THRESHOLD)
        .values_list("offer_id", flat=True)
    )
    promotional_changes = [
        change
        for change in changes
        if change.offer_id not in flagged_offer_ids
        and (
            (offer := offers_by_id.get(change.offer_id)) is None
            or is_promotional_context(
                title=offer.title,
                description=offer.description,
                terms=offer.terms,
                products=offer.products,
                price=offer.price,
                previous_price=offer.previous_price,
                discount_percentage=offer.discount_percentage,
            )
        )
    ]
    if not promotional_changes:
        logger.info(
            "No promotional new or improved offers detected; no summary emails to send"
        )
        return 0

    connection = get_connection(backend=email_backend)
    now = timezone.now()
    active_user_filter = Q(
        user__is_active=True,
        user__fl_deleted=False,
    ) & (
        Q(user__notifications_paused_until__isnull=True)
        | Q(user__notifications_paused_until__lte=now)
    )

    subscriptions = (
        BrandSubscription.objects.filter(active_user_filter, brand__fl_disabled=False)
        .select_related("user", "brand")
        .order_by("user_id", "brand_id")
    )
    keyword_alerts = (
        KeywordAlert.objects.filter(active_user_filter)
        .filter(Q(brand__isnull=True) | Q(brand__fl_disabled=False))
        .select_related("user", "brand")
        .order_by("user_id", "keyword")
    )

    subscriptions_by_user: dict[int, list[BrandSubscription]] = defaultdict(list)
    users_by_id = {}
    for subscription in subscriptions:
        subscriptions_by_user[subscription.user_id].append(subscription)
        users_by_id[subscription.user_id] = subscription.user

    alerts_by_user: dict[int, list[KeywordAlert]] = defaultdict(list)
    for alert in keyword_alerts:
        alerts_by_user[alert.user_id].append(alert)
        users_by_id[alert.user_id] = alert.user

    if not users_by_id:
        logger.info(
            "Detected %d new or improved offers, but no active user subscriptions "
            "were found; no summary emails to send",
            len(promotional_changes),
        )
        return 0

    reports_by_user: dict[int, list[OfferReport]] = defaultdict(list)
    for report in OfferReport.objects.filter(
        user_id__in=users_by_id.keys()
    ).select_related("offer"):
        reports_by_user[report.user_id].append(report)

    sent_count = 0
    eligible_users = 0
    for user_id, user in sorted(users_by_id.items()):
        user_reports = reports_by_user.get(user_id, [])
        reported_ids, learned_signatures = build_user_feedback_profile(user_reports)
        user_changes = [
            change
            for change in promotional_changes
            if (offer := offers_by_id.get(change.offer_id)) is None
            or not is_offer_filtered_by_feedback(
                offer,
                reported_ids,
                learned_signatures,
                flagged_offer_ids,
            )
        ]
        if not user_changes:
            continue

        user_subscriptions = subscriptions_by_user.get(user_id, [])
        user_alerts = alerts_by_user.get(user_id, [])
        summaries = _build_user_summary(user_subscriptions, user_changes)
        keyword_matches = _build_keyword_matches(
            user_alerts, user_changes, offers_by_id
        )
        if not summaries and not keyword_matches:
            continue

        eligible_users += 1
        subject = "VisionAlert: noutati la ofertele urmărite"
        message = _format_summary(summaries, keyword_matches)
        try:
            sent = send_mail(
                subject,
                message,
                settings.DEFAULT_FROM_EMAIL,
                [user.email],
                fail_silently=False,
                connection=connection,
            )
        except Exception:
            logger.exception(
                "Could not send offer summary to user %s",
                user.pk,
            )
            continue

        if sent != 1:
            logger.error("Email backend did not send summary to user %s", user.pk)
            continue
        sent_count += 1
        logger.info("Sent offer summary to user %s", user.pk)

    if eligible_users == 0:
        logger.info(
            "Detected %d new or improved offers, but no active subscribers "
            "matched their brands and categories; no summary emails to send",
            len(promotional_changes),
        )
    elif sent_count < eligible_users:
        logger.warning(
            "Sent %d of %d eligible offer summary emails",
            sent_count,
            eligible_users,
        )

    return sent_count


def _build_keyword_matches(
    alerts: list[KeywordAlert],
    changes: list[OfferChange],
    offers_by_id: dict[int, Offer],
) -> list[_KeywordMatch]:
    if not alerts:
        return []

    matches: list[_KeywordMatch] = []
    seen: set[tuple[str, int]] = set()
    for change in changes:
        offer = offers_by_id.get(change.offer_id)
        if offer is None:
            continue
        for alert in alerts:
            if alert.brand_id is not None and alert.brand_id != change.brand_id:
                continue
            key = (alert.keyword.casefold(), offer.pk)
            if key in seen:
                continue
            if keyword_matches_offer(
                keyword=alert.keyword,
                title=offer.title,
                description=offer.description,
                terms=offer.terms,
                products=offer.products,
                price=offer.price,
                previous_price=offer.previous_price,
                discount_percentage=offer.discount_percentage,
            ):
                seen.add(key)
                matches.append(
                    _KeywordMatch(
                        keyword=alert.keyword,
                        brand_name=change.brand_name,
                        offer_title=offer.title,
                    )
                )
    return matches


def _build_user_summary(
    subscriptions: list[BrandSubscription],
    changes: list[OfferChange],
) -> list[_BrandSummary]:
    subscriptions_by_brand = {item.brand_id: item for item in subscriptions}
    summaries: dict[int, _BrandSummary] = {}

    for change in changes:
        subscription = subscriptions_by_brand.get(change.brand_id)
        if subscription is None:
            continue

        report_categories = (
            list(change.categories)
            if change.categories
            else [(None, "Fără categorie")]
        )

        brand_summary = summaries.setdefault(
            change.brand_id, _BrandSummary(name=change.brand_name)
        )
        if change.change_type == "new":
            brand_summary.new_offer_ids.add(change.offer_id)
        else:
            brand_summary.improved_offer_ids.add(change.offer_id)

        for category_id, category_name in report_categories:
            category_summary = brand_summary.categories.setdefault(
                category_id, _CategorySummary(name=category_name)
            )
            if change.change_type == "new":
                category_summary.new_offer_ids.add(change.offer_id)
            else:
                category_summary.improved_offer_ids.add(change.offer_id)

    return sorted(summaries.values(), key=lambda summary: summary.name.casefold())


def _format_summary(
    summaries: list[_BrandSummary],
    keyword_matches: list[_KeywordMatch] | None = None,
) -> str:
    lines: list[str] = []
    if summaries:
        lines.append("Am găsit oferte noi sau îmbunătățite pentru brandurile urmărite:")
        lines.append("")
        for brand in summaries:
            new_count = len(brand.new_offer_ids)
            improved_count = len(brand.improved_offer_ids)
            lines.append(brand.name)
            lines.append(
                f"  Total: {_offer_count(new_count, 'nouă', 'noi')}; "
                f"{_offer_count(improved_count, 'îmbunătățită', 'îmbunătățite')}."
            )
            categories = sorted(
                brand.categories.values(),
                key=lambda category: category.name.casefold(),
            )
            for category in categories:
                category_new = len(category.new_offer_ids)
                category_improved = len(category.improved_offer_ids)
                lines.append(
                    f"  - {category.name}: "
                    f"{_offer_count(category_new, 'nouă', 'noi')}; "
                    f"{_offer_count(category_improved, 'îmbunătățită', 'îmbunătățite')}."
                )
            lines.append("")

    if keyword_matches:
        lines.append("Alerte pentru cuvintele tale cheie:")
        for match in keyword_matches:
            lines.append(
                f"  - [{match.keyword}] {match.brand_name}: {match.offer_title}"
            )
        lines.append("")

    return "\n".join(lines).rstrip()


def _offer_count(count: int, singular: str, plural: str) -> str:
    return f"{count} ofertă {singular}" if count == 1 else f"{count} oferte {plural}"