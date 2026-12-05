from __future__ import annotations

import re
import unicodedata

_NON_PROMOTIONAL_PATTERNS = (
    r"\b(?:angajam|angajari|cariere|post vacant|recrutare|echipa noastra cauta)\b",
    r"\b(?:program de functionare|programul magazinelor|modificare program|inchis temporar)\b",
    r"\b(?:stoc epuizat|indisponibil momentan|produs indisponibil|retras de la vanzare)\b",
    r"\b(?:comunicat de presa|raport financiar|termeni generali de utilizare)\b",
)

_EXCLUSION_PREFIX_PATTERN = (
    r"(?:nu se aplica(?: la| pentru)?|nu este valabil(?:a)?(?: la| pentru)?|"
    r"nu include|exclus(?:iv)?|exceptand|cu exceptia|fara|stoc epuizat(?: la| pentru)?|"
    r"indisponibil(?: la| pentru)?|nu face parte din(?: oferta| promotie)?)"
)

FALSE_OFFER_REPORT_THRESHOLD = 2


def normalize_ro_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    ascii_text = decomposed.encode("ascii", "ignore").decode("ascii").casefold()
    return re.sub(r"\s+", " ", ascii_text).strip()


def offer_feedback_signatures(title: str, products: list[str] | None = None) -> set[str]:
    signatures: set[str] = set()
    normalized_title = normalize_ro_text(title)
    if normalized_title:
        signatures.add(f"title:{normalized_title}")
    normalized_products = sorted(
        normalize_ro_text(item) for item in (products or []) if normalize_ro_text(item)
    )
    if normalized_products:
        signatures.add("products:" + "|".join(normalized_products))
    return signatures


def build_user_feedback_profile(reports) -> tuple[set[int], dict[int, set[str]]]:
    reported_offer_ids: set[int] = set()
    learned_signatures_by_brand: dict[int, set[str]] = {}
    for report in reports:
        reported_offer_ids.add(report.offer_id)
        offer = report.offer
        brand_signatures = learned_signatures_by_brand.setdefault(offer.brand_id, set())
        brand_signatures.update(
            offer_feedback_signatures(offer.title, offer.products)
        )
    return reported_offer_ids, learned_signatures_by_brand


def is_offer_filtered_by_feedback(
    offer,
    reported_offer_ids: set[int],
    learned_signatures_by_brand: dict[int, set[str]],
    globally_flagged_offer_ids: set[int] | None = None,
) -> bool:
    if offer.id in reported_offer_ids:
        return True
    if globally_flagged_offer_ids and offer.id in globally_flagged_offer_ids:
        return True
    brand_signatures = learned_signatures_by_brand.get(offer.brand_id)
    if not brand_signatures:
        return False
    return bool(
        brand_signatures & offer_feedback_signatures(offer.title, offer.products)
    )


def is_promotional_context(
    title: str,
    description: str = "",
    terms: str = "",
    products: list[str] | None = None,
    price: object = None,
    previous_price: object = None,
    discount_percentage: object = None,
) -> bool:
    combined = normalize_ro_text(
        " ".join(
            [
                title or "",
                description or "",
                terms or "",
                " ".join(products or []),
            ]
        )
    )
    if not combined:
        return False

    has_price_or_discount = any(
        value is not None for value in (price, previous_price, discount_percentage)
    )
    for pattern in _NON_PROMOTIONAL_PATTERNS:
        if re.search(pattern, combined) and not has_price_or_discount:
            return False

    return True


def _clause_is_excluded(clause: str, normalized_keyword: str) -> bool:
    escaped_kw = re.escape(normalized_keyword)
    exclusion_regex = re.compile(
        rf"\b{_EXCLUSION_PREFIX_PATTERN}\b[^.;!\n]{{0,50}}\b{escaped_kw}\b"
    )
    if exclusion_regex.search(clause):
        return True
    reverse_exclusion_regex = re.compile(
        rf"\b{escaped_kw}\b[^.;!\n]{{0,30}}\b(?:stoc epuizat|indisponibil|exclus|nu este inclus)\b"
    )
    return bool(reverse_exclusion_regex.search(clause))


def keyword_matches_offer(
    keyword: str,
    title: str,
    description: str = "",
    terms: str = "",
    products: list[str] | None = None,
    price: object = None,
    previous_price: object = None,
    discount_percentage: object = None,
) -> bool:
    normalized_keyword = normalize_ro_text(keyword)
    if not normalized_keyword:
        return False

    if not is_promotional_context(
        title=title,
        description=description,
        terms=terms,
        products=products,
        price=price,
        previous_price=previous_price,
        discount_percentage=discount_percentage,
    ):
        return False

    escaped_kw = re.escape(normalized_keyword)
    word_regex = re.compile(rf"(?<![a-z0-9]){escaped_kw}(?![a-z0-9])")

    normalized_products = [normalize_ro_text(product) for product in (products or [])]
    for product_text in normalized_products:
        if word_regex.search(product_text) and not _clause_is_excluded(
            product_text, normalized_keyword
        ):
            return True

    raw_segments = re.split(
        r"[.;!\n]+",
        " ".join(part for part in (title, description, terms) if part),
    )
    positive_match = False
    for segment in raw_segments:
        normalized_segment = normalize_ro_text(segment)
        if not normalized_segment or not word_regex.search(normalized_segment):
            continue
        if _clause_is_excluded(normalized_segment, normalized_keyword):
            continue
        positive_match = True

    return positive_match