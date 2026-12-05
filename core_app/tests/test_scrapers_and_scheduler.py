from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from core_app.scraping.scrapers.altex import _parse_altex_card
from core_app.scraping.scrapers.kaufland import _parse_kaufland_tile
from core_app.scraping.scrapers.sinsay import _parse_sinsay_card
from core_app.scraping.scrapers.steam import _parse_steam_row


class AdditionalCategoryScrapersTests(SimpleTestCase):
    def test_parses_steam_special_offer_row(self):
        html = """
        <a class="search_result_row" href="https://store.steampowered.com/app/1091500/Cyberpunk_2077/?snr=1_7">
            <img src="https://cdn.akamai.steamstatic.com/steam/apps/1091500/capsule.jpg" />
            <span class="title">Cyberpunk 2077</span>
            <div class="discount_pct">-50%</div>
            <div class="discount_original_price">250,00 lei</div>
            <div class="discount_final_price">125,00 lei</div>
        </a>
        """
        row = BeautifulSoup(html, "html.parser").select_one("a.search_result_row")
        offer = _parse_steam_row(row, "https://store.steampowered.com/specials")

        self.assertEqual(offer.title, "Cyberpunk 2077")
        self.assertEqual(
            offer.source_url,
            "https://store.steampowered.com/app/1091500/Cyberpunk_2077/",
        )
        self.assertEqual(offer.discount_percentage, Decimal("50"))
        self.assertEqual(offer.previous_price, "250,00 lei")
        self.assertEqual(offer.price, "125,00 lei")

    def test_parses_kaufland_offer_tile(self):
        html = """
        <div class="m-offer-tile">
            <a class="m-offer-tile__link" href="/oferte/produs-123.html">
                <img data-src="/images/cafea.jpg" />
                <div class="m-offer-tile__subtitle">Jacobs</div>
                <div class="m-offer-tile__title">Cafea boabe</div>
                <div class="m-offer-tile__quantity">500 g</div>
                <div class="a-pricetag__discount">-30%</div>
                <div class="a-pricetag__old-price">45,99</div>
                <div class="a-pricetag__price">31,99</div>
            </a>
        </div>
        """
        tile = BeautifulSoup(html, "html.parser").select_one(".m-offer-tile")
        offer = _parse_kaufland_tile(
            tile,
            "https://www.kaufland.ro/oferte/prezentare-generala-oferte.html",
            1,
        )

        self.assertEqual(offer.title, "Jacobs Cafea boabe")
        self.assertEqual(offer.description, "500 g")
        self.assertEqual(offer.discount_percentage, Decimal("30"))
        self.assertEqual(offer.previous_price, "45,99")
        self.assertEqual(offer.price, "31,99")

    def test_parses_altex_product_card(self):
        offer = _parse_altex_card(
            {
                "title": "Casti Wireless Sony WH-1000XM5",
                "href": "https://altex.ro/casti-sony/cpd/CASWH1000XM5/",
                "price": "1.299,90 lei",
                "previous_price": "1.699,90 lei",
                "discount": "-23%",
                "image": "https://cdna.altex.ro/sony.jpg",
            },
            "https://altex.ro/promo/",
        )

        self.assertEqual(offer.title, "Casti Wireless Sony WH-1000XM5")
        self.assertEqual(offer.discount_percentage, Decimal("23"))
        self.assertEqual(offer.price, "1.299,90 lei")

    def test_parses_sinsay_product_card(self):
        offer = _parse_sinsay_card(
            {
                "title": "Hanorac bumbac basic",
                "href": "https://www.sinsay.com/ro/ro/hanorac-12345",
                "price": "39,99 RON",
                "previous_price": "59,99 RON",
                "discount": "-33%",
                "image": "https://static.sinsay.com/hanorac.jpg",
            },
            "https://www.sinsay.com/ro/ro/all/oferta-speciala",
        )

        self.assertEqual(offer.title, "Hanorac bumbac basic")
        self.assertEqual(offer.discount_percentage, Decimal("33"))
        self.assertEqual(offer.price, "39,99 RON")


class AutomaticScrapeSchedulerTests(SimpleTestCase):
    @patch("core_app.management.commands.scrape_offers.time.sleep")
    @patch("core_app.management.commands.scrape_offers.run_pipeline")
    def test_continuous_interval_runs_pipeline_periodically(
        self, run_pipeline_mock, sleep_mock
    ):
        from core_app.scraping.pipeline import PipelineSummary

        run_pipeline_mock.return_value = PipelineSummary(
            scraped=4,
            created=1,
            updated=3,
            skipped_brands=(),
            priced_offers=2,
            images_not_persisted=0,
            emails_sent=1,
        )

        call_command(
            "scrape_offers",
            interval=15,
            max_runs=2,
            stdout=StringIO(),
        )

        self.assertEqual(run_pipeline_mock.call_count, 2)
        sleep_mock.assert_called_once_with(900)

    def test_rejects_negative_interval(self):
        with self.assertRaises(CommandError):
            call_command("scrape_offers", interval=-5, stdout=StringIO())