from __future__ import annotations

import logging
from collections import defaultdict
from datetime import timedelta
from dataclasses import dataclass, field
from typing import Literal

from django.conf import settings
from django.core.mail import get_connection, send_mail
from django.db.models import Count, Q
from django.utils import timezone

from core_app.models import (
    BrandSubscription,
    KeywordAlert,
    Offer,
    OfferReport,
    PendingNotification,
)
from core_app.preferences import effective_min_discount, passes_min_discount
from core_app.scraping.context_analysis import (
    FALSE_OFFER_REPORT_THRESHOLD,
    build_user_feedback_profile,
    is_offer_filtered_by_feedback,
    is_promotional_context,
    keyword_matches_offer,
)

logger = logging.getLogger("core_app.scraping.pipeline")

# Offers queued for a paused user are dropped after this many days (the pause maximum).
PENDING_RETENTION_DAYS = 30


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
    now = timezone.now()
    PendingNotification.objects.filter(
        created_at__lt=now - timedelta(days=PENDING_RETENTION_DAYS)
    ).delete()
    pending_rows = list(
        PendingNotification.objects.select_related("offer__brand").prefetch_related(
            "offer__categories"
        )
    )
    if not changes and not pending_rows:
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
    for row in pending_rows:
        offers_by_id.setdefault(row.offer_id, row.offer)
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
    if not promotional_changes and not pending_rows:
        logger.info(
            "No promotional new or improved offers detected; no summary emails to send"
        )
        return 0

    connection = get_connection(backend=email_backend)
    # Paused users are kept here: their offers wait in the queue instead of being lost.
    active_user_filter = Q(user__is_active=True, user__fl_deleted=False)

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

    pending_by_user: dict[int, list[PendingNotification]] = defaultdict(list)
    for row in pending_rows:
        pending_by_user[row.user_id].append(row)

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

        def is_visible(change: OfferChange) -> bool:
            offer = offers_by_id.get(change.offer_id)
            return offer is None or not is_offer_filtered_by_feedback(
                offer,
                reported_ids,
                learned_signatures,
                flagged_offer_ids,
            )

        current_changes = [
            change for change in promotional_changes if is_visible(change)
        ]
        user_subscriptions = subscriptions_by_user.get(user_id, [])
        user_alerts = alerts_by_user.get(user_id, [])

        if _is_paused(user, now):
            _queue_changes(
                user, current_changes, offers_by_id, user_subscriptions, user_alerts
            )
            continue

        queued_rows = pending_by_user.get(user_id, [])
        queued_changes = [
            change
            for change in _changes_from_pending(queued_rows, now)
            if change.offer_id not in flagged_offer_ids and is_visible(change)
        ]
        user_changes = _merge_changes(current_changes, queued_changes)
        if not user_changes:
            _delete_pending(queued_rows)
            continue

        summaries = _build_user_summary(
            user_subscriptions,
            user_changes,
            offers_by_id=offers_by_id,
            default_min_discount=user.min_discount_percentage,
        )
        keyword_matches = _build_keyword_matches(
            user_alerts, user_changes, offers_by_id
        )
        if not summaries and not keyword_matches:
            _delete_pending(queued_rows)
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
        _delete_pending(queued_rows)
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


def _is_paused(user, now) -> bool:
    paused_until = user.notifications_paused_until
    return paused_until is not None and paused_until > now


def _queue_changes(
    user,
    changes: list[OfferChange],
    offers_by_id: dict[int, Offer],
    subscriptions: list[BrandSubscription],
    alerts: list[KeywordAlert],
) -> None:
    """Keep the offers a paused user cares about until the pause is over."""
    subscribed_brand_ids = {subscription.brand_id for subscription in subscriptions}
    for change in changes:
        if change.offer_id not in offers_by_id:
            continue
        relevant = change.brand_id in subscribed_brand_ids or any(
            alert.brand_id is None or alert.brand_id == change.brand_id
            for alert in alerts
        )
        if not relevant:
            continue
        pending, created = PendingNotification.objects.get_or_create(
            user=user,
            offer_id=change.offer_id,
            defaults={"change_type": change.change_type},
        )
        if (
            not created
            and change.change_type == "new"
            and pending.change_type != "new"
        ):
            pending.change_type = "new"
            pending.save(update_fields=["change_type"])


def _changes_from_pending(rows: list[PendingNotification], now) -> list[OfferChange]:
    changes = []
    for row in rows:
        offer = row.offer
        if offer.brand.fl_disabled:
            continue
        if offer.valid_until is not None and offer.valid_until < now:
            continue
        changes.append(
            OfferChange(
                brand_id=offer.brand_id,
                brand_name=offer.brand.name,
                offer_id=offer.pk,
                change_type=row.change_type,
                categories=tuple(
                    sorted(
                        ((category.pk, category.name) for category in offer.categories.all()),
                        key=lambda item: item[1],
                    )
                ),
            )
        )
    return changes


def _merge_changes(
    current: list[OfferChange], queued: list[OfferChange]
) -> list[OfferChange]:
    """One entry per offer; an offer that was new at some point stays "new"."""
    merged = {change.offer_id: change for change in queued}
    for change in current:
        existing = merged.get(change.offer_id)
        if (
            existing is not None
            and existing.change_type == "new"
            and change.change_type == "improved"
        ):
            continue
        merged[change.offer_id] = change
    return list(merged.values())


def _delete_pending(rows: list[PendingNotification]) -> None:
    if rows:
        PendingNotification.objects.filter(pk__in=[row.pk for row in rows]).delete()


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
    offers_by_id: dict[int, Offer] | None = None,
    default_min_discount: int | None = None,
) -> list[_BrandSummary]:
    subscriptions_by_brand = {item.brand_id: item for item in subscriptions}
    summaries: dict[int, _BrandSummary] = {}

    for change in changes:
        subscription = subscriptions_by_brand.get(change.brand_id)
        if subscription is None:
            continue

        offer = offers_by_id.get(change.offer_id) if offers_by_id else None
        if offer is not None:
            threshold = effective_min_discount(
                subscription.min_discount_percentage, default_min_discount
            )
            if not passes_min_discount(offer.discount_percentage, threshold):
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