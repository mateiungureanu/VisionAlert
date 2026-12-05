from __future__ import annotations

import logging
import re
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from core_app.scraping.contracts import ScrapedOffer

OFFERS_URL = "https://store.steampowered.com/search/results/?specials=1&cc=ro"
STEAM_DOMAIN = "steampowered.com"
REQUEST_TIMEOUT = 30
logger = logging.getLogger(__name__)


def scrape_steam_offers(url: str = OFFERS_URL) -> list[ScrapedOffer]:
    if not _is_steam_url(url):
        raise ValueError("Steam offers URL must use the steampowered.com domain")

    logger.info("Steam: loading specials page")
    response = requests.get(
        url,
        headers={"Accept-Language": "ro-RO,ro;q=0.9,en;q=0.8"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    rows = soup.select("a.search_result_row")
    if not rows:
        raise ValueError(f"No Steam offer rows found at {url}")

    offers: list[ScrapedOffer] = []
    seen_urls: set[str] = set()
    for row in rows:
        offer = _parse_steam_row(row, url)
        if offer.source_url in seen_urls:
            continue
        seen_urls.add(offer.source_url)
        offers.append(offer)
    return offers


def _is_steam_url(url: str) -> bool:
    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    return parsed.scheme in {"http", "https"} and (
        hostname == STEAM_DOMAIN or hostname.endswith(f".{STEAM_DOMAIN}")
    )


def _parse_steam_row(row, base_url: str) -> ScrapedOffer:
    title_node = row.select_one(".title")
    title = title_node.get_text(" ", strip=True) if title_node else ""
    if not title:
        raise ValueError("Steam offer row has no title")

    href = (row.get("href") or "").strip()
    source_url = urljoin(base_url, href).split("?", 1)[0]
    if not source_url or not _is_steam_url(source_url):
        raise ValueError(f"Invalid Steam offer URL: {source_url!r}")

    discount_node = row.select_one(".discount_pct")
    raw_discount = discount_node.get_text(" ", strip=True) if discount_node else ""
    discount_percentage = None
    if raw_discount:
        match = re.search(r"(\d+(?:[.,]\d+)?)\s*%", raw_discount)
        if match:
            discount_percentage = Decimal(match.group(1).replace(",", "."))

    original_node = row.select_one(".discount_original_price")
    final_node = row.select_one(".discount_final_price")
    previous_price = (
        original_node.get_text(" ", strip=True) if original_node else None
    ) or None
    price = (final_node.get_text(" ", strip=True) if final_node else None) or None

    image_node = row.select_one("img")
    raw_image = (image_node.get("src") or "").strip() if image_node else ""
    image_url = urljoin(base_url, raw_image) if raw_image else None

    return ScrapedOffer(
        title=title,
        source_url=source_url,
        products=[title],
        description=f"Reducere Steam la {title}" if discount_percentage else "",
        image_url=image_url,
        price=price,
        previous_price=previous_price,
        discount_percentage=discount_percentage,
    )