from __future__ import annotations

import logging
import re
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import sync_playwright

from core_app.scraping.contracts import ScrapedOffer

OFFERS_URL = "https://altex.ro/promo/"
ALTEX_DOMAIN = "altex.ro"
REQUEST_TIMEOUT_MS = 30_000
logger = logging.getLogger(__name__)


def scrape_altex_offers(url: str = OFFERS_URL) -> list[ScrapedOffer]:
    if not _is_altex_url(url):
        raise ValueError("Altex offers URL must use the altex.ro domain")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="ro-RO")
            page.goto(url, wait_until="domcontentloaded", timeout=REQUEST_TIMEOUT_MS)
            page.wait_for_selector(
                "li.Products-item, a[href*='/cpd/'], a[href*='/promo/']",
                timeout=REQUEST_TIMEOUT_MS,
            )
            cards = page.locator("li.Products-item, .Product").evaluate_all(
                """cards => cards.map(card => {
                    const link = card.querySelector('a[href]');
                    const titleNode = card.querySelector('.Product-name, h2, [class*="title"]');
                    const priceNode = card.querySelector('.Price-int, [class*="Price-current"]');
                    const oldPriceNode = card.querySelector('[class*="Price-old"], del');
                    const discountNode = card.querySelector('[class*="discount"], [class*="badge"]');
                    const img = card.querySelector('img');
                    return {
                        title: (titleNode?.innerText || link?.getAttribute('title') || '').trim(),
                        href: link?.href || '',
                        price: priceNode?.innerText.trim() || '',
                        previous_price: oldPriceNode?.innerText.trim() || '',
                        discount: discountNode?.innerText.trim() || '',
                        image: img?.currentSrc || img?.src || '',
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
        offer = _parse_altex_card(card, url)
        if offer.source_url in seen_urls:
            continue
        seen_urls.add(offer.source_url)
        offers.append(offer)
    return offers


def _is_altex_url(url: str) -> bool:
    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    return parsed.scheme in {"http", "https"} and (
        hostname == ALTEX_DOMAIN or hostname.endswith(f".{ALTEX_DOMAIN}")
    )


def _parse_altex_card(card: dict[str, str], page_url: str) -> ScrapedOffer:
    title = card["title"].strip()
    if not title:
        raise ValueError("Altex product card has no title")

    source_url = card["href"].strip()
    if not source_url or not _is_altex_url(source_url):
        raise ValueError(f"Invalid Altex product URL: {source_url!r}")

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