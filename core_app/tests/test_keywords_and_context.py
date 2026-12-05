from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from core_app.models import Brand, KeywordAlert, Offer, User
from core_app.scraping.notifications import OfferChange, send_offer_summaries


class KeywordAlertsAndContextTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="keyword-user",
            email="keyword@example.test",
            password="test-password",
        )
        self.kfc = Brand.objects.create(
            name="KFC",
            official_website="https://kfc.ro",
        )
        self.tei = Brand.objects.create(
            name="Farmacia Tei",
            official_website="https://farmaciatei.ro",
        )
        self.client.force_authenticate(user=self.user)

    def test_create_list_and_delete_keyword_alert(self):
        Offer.objects.create(
            brand=self.kfc,
            title="Meniu Crispy Strips cu 25% reducere",
            discount_percentage=Decimal("25.00"),
        )
        url = reverse("keyword-alert-list")
        created = self.client.post(
            url,
            {"keyword": "Crispy", "brand_id": self.kfc.id},
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.assertEqual(created.data["keyword"], "Crispy")
        self.assertEqual(created.data["brand_name"], "KFC")
        self.assertEqual(created.data["matching_offers_count"], 1)

        duplicate = self.client.post(
            url,
            {"keyword": "crispy", "brand_id": self.kfc.id},
            format="json",
        )
        self.assertEqual(duplicate.status_code, status.HTTP_400_BAD_REQUEST)

        deleted = self.client.delete(
            reverse("keyword-alert-delete", args=[created.data["id"]])
        )
        self.assertEqual(deleted.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(KeywordAlert.objects.filter(user=self.user).exists())

    def test_smart_context_ignores_excluded_and_non_promotional_keyword_mentions(self):
        KeywordAlert.objects.create(user=self.user, keyword="Cerave")

        promotional = Offer.objects.create(
            brand=self.tei,
            title="20% reducere la gama CeraVe pentru ten",
            discount_percentage=Decimal("20.00"),
        )
        excluded = Offer.objects.create(
            brand=self.tei,
            title="20% reducere la dermatocosmetice",
            description="Promoția nu se aplică la CeraVe și produsele deja reduse.",
            discount_percentage=Decimal("20.00"),
        )
        non_promotional = Offer.objects.create(
            brand=self.tei,
            title="Angajăm consilier dermatocosmetice CeraVe în farmacii",
            description="Trimite CV-ul tău pentru post vacant în echipa noastră.",
        )
        out_of_stock = Offer.objects.create(
            brand=self.tei,
            title="Anunț stoc epuizat pentru produsele CeraVe",
            description="Momentan stoc epuizat în depozit.",
        )

        response = self.client.get(reverse("keyword-alert-offers"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned_ids = [item["id"] for item in response.data]
        self.assertEqual(returned_ids, [promotional.id])
        self.assertNotIn(excluded.id, returned_ids)
        self.assertNotIn(non_promotional.id, returned_ids)
        self.assertNotIn(out_of_stock.id, returned_ids)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        DEFAULT_FROM_EMAIL="alerts@example.test",
    )
    def test_sends_keyword_alert_email_only_for_promotional_context(self):
        KeywordAlert.objects.create(user=self.user, keyword="Zinger")

        false_alarm_offer = Offer.objects.create(
            brand=self.kfc,
            title="Reducere la meniul zilei",
            terms="Oferta nu include Zinger sau produsele din gama nouă.",
        )
        sent_false = send_offer_summaries(
            [
                OfferChange(
                    brand_id=self.kfc.id,
                    brand_name=self.kfc.name,
                    offer_id=false_alarm_offer.id,
                    change_type="new",
                    categories=(),
                )
            ]
        )
        self.assertEqual(sent_false, 0)
        self.assertEqual(len(mail.outbox), 0)

        real_offer = Offer.objects.create(
            brand=self.kfc,
            title="Meniu Zinger la preț special",
            price=Decimal("24.50"),
        )
        sent_real = send_offer_summaries(
            [
                OfferChange(
                    brand_id=self.kfc.id,
                    brand_name=self.kfc.name,
                    offer_id=real_offer.id,
                    change_type="new",
                    categories=(),
                )
            ]
        )
        self.assertEqual(sent_real, 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("[Zinger] KFC: Meniu Zinger la preț special", mail.outbox[0].body)