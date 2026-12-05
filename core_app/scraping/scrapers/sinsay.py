from __future__ import annotations

import logging
import re
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import sync_playwright

from core_app.scraping.contracts import ScrapedOffer

OFFERS_URL = "https://www.sinsay.com/ro/ro/all/oferta-speciala"
SINSAY_DOMAIN = "sinsay.com"
REQUEST_TIMEOUT_MS = 30_000
logger = logging.getLogger(__name__)


def scrape_sinsay_offers(url: str = OFFERS_URL) -> list[ScrapedOffer]:
    if not _is_sinsay_url(url):
        raise ValueError("Sinsay offers URL must use the sinsay.com domain")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="ro-RO")
            page.goto(url, wait_until="domcontentloaded", timeout=REQUEST_TIMEOUT_MS)
            page.wait_for_selector(
                "article.es-product, [data-sku]",
                timeout=REQUEST_TIMEOUT_MS,
            )
            cards = page.locator("article.es-product, [data-sku]").evaluate_all(
                """cards => cards.map(card => {
                    const titleLink = card.querySelector('.es-product-name a, h3 a, a[href]');
                    const currentPrice = card.querySelector('.es-discount-price, .es-final-price');
                    const oldPrice = card.querySelector('.es-regular-price, del');
                    const discountNode = card.querySelector('.es-product-discount, [class*="discount"]');
                    const image = card.querySelector('img');
                    return {
                        title: titleLink?.innerText.trim() || '',
                        href: titleLink?.href || '',
                        price: currentPrice?.innerText.trim() || '',
                        previous_price: oldPrice?.innerText.trim() || '',
                        discount: discountNode?.innerText.trim() || '',
                        image: image?.currentSrc || image?.src || '',
                    };
                })"""
            )
        finally:
            browser.close()

    offers: list[ScrapedOffer] = []
    seen_urls: set[str] = set()
    for card in cards:
        if not card.get("title") or not card.get("href"):
            continue
        offer = _parse_sinsay_card(card, url)
        if offer.source_url in seen_urls:
            continue
        seen_urls.add(offer.source_url)
        offers.append(offer)
    return offers


def _is_sinsay_url(url: str) -> bool:
    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    return parsed.scheme in {"http", "https"} and (
        hostname == SINSAY_DOMAIN or hostname.endswith(f".{SINSAY_DOMAIN}")
    )


def _parse_sinsay_card(card: dict[str, str], page_url: str) -> ScrapedOffer:
    title = card["title"].strip()
    if not title:
        raise ValueError("Sinsay product card has no title")

    source_url = card["href"].strip()
    if not source_url or not _is_sinsay_url(source_url):
        raise ValueError(f"Invalid Sinsay product URL: {source_url!r}")

    raw_discount = card.get("discount", "").strip()
    discount_percentage = None
    if raw_discount:
        match = re.search(r"(\d+(?:[.,]\d+)?)\s*%", raw_discount)
        if match:
            discount_percentage = Decimal(match.group(1).replace(",", "."))

    price = card.get("price", "").strip() or None
    previous_price = card.get("previous_price", "").strip() or None
    image = card.get("image", "").strip()

    return ScrapedOffer(
        title=title,
        source_url=source_url,
        products=[title],
        image_url=urljoin(page_url, image) if image else None,
        price=price,
        previous_price=previous_price,
        discount_percentage=discount_percentage,
    )