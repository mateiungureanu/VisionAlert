from __future__ import annotations

import logging
import re
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from core_app.scraping.contracts import ScrapedOffer

OFFERS_URL = (
    "https://www.kaufland.ro/oferte/prezentare-generala-oferte.html"
    "?kloffer-category=0001_TopArticle"
)
KAUFLAND_DOMAIN = "kaufland.ro"
REQUEST_TIMEOUT = 30
logger = logging.getLogger(__name__)


def scrape_kaufland_offers(url: str = OFFERS_URL) -> list[ScrapedOffer]:
    if not _is_kaufland_url(url):
        raise ValueError("Kaufland offers URL must use the kaufland.ro domain")

    logger.info("Kaufland: loading offers page")
    response = requests.get(url, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    tiles = soup.select(".m-offer-tile")
    if not tiles:
        raise ValueError(f"No Kaufland offer tiles found at {url}")

    offers: list[ScrapedOffer] = []
    seen_urls: set[str] = set()
    for index, tile in enumerate(tiles, start=1):
        offer = _parse_kaufland_tile(tile, url, index)
        if offer.source_url in seen_urls:
            continue
        seen_urls.add(offer.source_url)
        offers.append(offer)
    return offers


def _is_kaufland_url(url: str) -> bool:
    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    return parsed.scheme in {"http", "https"} and (
        hostname == KAUFLAND_DOMAIN or hostname.endswith(f".{KAUFLAND_DOMAIN}")
    )


def _parse_kaufland_tile(tile, page_url: str, index: int) -> ScrapedOffer:
    subtitle_node = tile.select_one(".m-offer-tile__subtitle")
    title_node = tile.select_one(".m-offer-tile__title")
    parts = [
        node.get_text(" ", strip=True)
        for node in (subtitle_node, title_node)
        if node and node.get_text(" ", strip=True)
    ]
    title = " ".join(parts).strip()
    if not title:
        raise ValueError(f"Kaufland offer tile #{index} has no title")

    link_node = tile.select_one("a.m-offer-tile__link[href], a[href]")
    href = (link_node.get("href") or "").strip() if link_node else ""
    source_url = urljoin(page_url, href) if href else f"{page_url}#offer-{index}"
    if not _is_kaufland_url(source_url):
        raise ValueError(f"Invalid Kaufland offer URL: {source_url!r}")

    quantity_node = tile.select_one(".m-offer-tile__quantity")
    description = quantity_node.get_text(" ", strip=True) if quantity_node else ""

    discount_node = tile.select_one(".a-pricetag__discount")
    raw_discount = discount_node.get_text(" ", strip=True) if discount_node else ""
    discount_percentage = None
    if raw_discount:
        match = re.search(r"(\d+(?:[.,]\d+)?)\s*%", raw_discount)
        if match:
            discount_percentage = Decimal(match.group(1).replace(",", "."))

    old_price_node = tile.select_one(".a-pricetag__old-price")
    price_node = tile.select_one(".a-pricetag__price")
    previous_price = (
        old_price_node.get_text(" ", strip=True) if old_price_node else None
    ) or None
    price = (price_node.get_text(" ", strip=True) if price_node else None) or None

    image_node = tile.select_one("img")
    raw_image = ""
    if image_node:
        raw_image = (
            image_node.get("data-src") or image_node.get("src") or ""
        ).strip()
    image_url = urljoin(page_url, raw_image) if raw_image else None

    return ScrapedOffer(
        title=title,
        source_url=source_url,
        products=[title],
        description=description,
        image_url=image_url,
        price=price,
        previous_price=previous_price,
        discount_percentage=discount_percentage,
    )