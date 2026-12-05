from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from core_app.models import Brand, BrandSubscription, Offer, OfferReport, User
from core_app.scraping.notifications import OfferChange, send_offer_summaries


class OfferReportFeedbackTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="reporter",
            email="reporter@example.test",
            password="test-password",
        )
        self.second_user = User.objects.create_user(
            username="second-reporter",
            email="second@example.test",
            password="test-password",
        )
        self.third_user = User.objects.create_user(
            username="third-user",
            email="third@example.test",
            password="test-password",
        )
        self.kfc = Brand.objects.create(
            name="KFC",
            official_website="https://kfc.ro",
        )
        BrandSubscription.objects.create(
            user=self.user,
            brand=self.kfc,
            is_favorite=True,
        )
        BrandSubscription.objects.create(
            user=self.third_user,
            brand=self.kfc,
            is_favorite=True,
        )
        self.client.force_authenticate(user=self.user)

    def test_reporting_offer_hides_it_and_learns_to_filter_future_similar_offers(self):
        reported_offer = Offer.objects.create(
            brand=self.kfc,
            title="Meniu Dublu Crispy",
            products=["Dublu Crispy"],
            price=Decimal("32.00"),
        )
        good_offer = Offer.objects.create(
            brand=self.kfc,
            title="Bucket Aniversar",
            products=["Bucket Aniversar"],
            price=Decimal("49.00"),
        )

        report_url = reverse("offer-report", args=[reported_offer.id])
        response = self.client.post(
            report_url,
            {"reason": "irrelevant", "comment": "Nu mă interesează acest produs"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(OfferReport.objects.filter(user=self.user).count(), 1)

        mine = self.client.get(reverse("my-offers"))
        self.assertEqual([offer["id"] for offer in mine.data], [good_offer.id])

        similar_future_offer = Offer.objects.create(
            brand=self.kfc,
            title="Ofertă nouă la Dublu Crispy",
            products=["Dublu Crispy"],
            price=Decimal("29.00"),
        )
        mine_after = self.client.get(reverse("my-offers"))
        self.assertEqual([offer["id"] for offer in mine_after.data], [good_offer.id])
        self.assertNotIn(
            similar_future_offer.id,
            [offer["id"] for offer in mine_after.data],
        )

        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            DEFAULT_FROM_EMAIL="alerts@example.test",
        ):
            sent = send_offer_summaries(
                [
                    OfferChange(
                        brand_id=self.kfc.id,
                        brand_name=self.kfc.name,
                        offer_id=similar_future_offer.id,
                        change_type="new",
                        categories=(),
                    )
                ]
            )
            self.assertEqual(sent, 1)
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(mail.outbox[0].to, ["third@example.test"])

    def test_consensus_false_offer_reports_suppress_offer_for_everyone(self):
        false_offer = Offer.objects.create(
            brand=self.kfc,
            title="Promotie greșită 99% reducere",
            discount_percentage=Decimal("99.00"),
        )
        OfferReport.objects.create(
            user=self.user,
            offer=false_offer,
            reason=OfferReport.Reason.FALSE_OFFER,
        )
        OfferReport.objects.create(
            user=self.second_user,
            offer=false_offer,
            reason=OfferReport.Reason.FALSE_OFFER,
        )

        self.client.force_authenticate(user=self.third_user)
        mine = self.client.get(reverse("my-offers"))
        self.assertEqual(mine.data, [])