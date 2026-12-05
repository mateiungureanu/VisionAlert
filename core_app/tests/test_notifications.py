from datetime import timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from core_app.models import Brand, BrandSubscription, Category, User
from core_app.scraping.notifications import OfferChange, send_offer_summaries


class OfferNotificationTests(TestCase):
    def test_selected_categories_do_not_suppress_brand_alerts(self):
        user = User.objects.create_user(
            username="category-subscriber",
            email="category-subscriber@example.test",
            password="test-password",
        )
        brand = Brand.objects.create(
            name="Farmacia Tei",
            official_website="https://www.farmaciatei.ro",
        )
        subscription = BrandSubscription.objects.create(user=user, brand=brand)
        category = Category.objects.create(brand=brand, name="Selected")
        subscription.categories.add(category)

        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            DEFAULT_FROM_EMAIL="alerts@example.test",
        ):
            sent = send_offer_summaries(
                [
                    OfferChange(
                        brand_id=brand.pk,
                        brand_name=brand.name,
                        offer_id=1,
                        change_type="new",
                        categories=((999, "Different category"),),
                    )
                ]
            )

        self.assertEqual(sent, 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Different category", mail.outbox[0].body)

    def test_paused_notifications_skip_user_until_snooze_expires(self):
        paused_user = User.objects.create_user(
            username="paused-user",
            email="paused@example.test",
            password="test-password",
            notifications_paused_until=timezone.now() + timedelta(hours=4),
        )
        expired_snooze_user = User.objects.create_user(
            username="expired-snooze-user",
            email="active@example.test",
            password="test-password",
            notifications_paused_until=timezone.now() - timedelta(minutes=5),
        )
        brand = Brand.objects.create(
            name="KFC",
            official_website="https://kfc.ro",
        )
        BrandSubscription.objects.create(user=paused_user, brand=brand)
        BrandSubscription.objects.create(user=expired_snooze_user, brand=brand)

        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            DEFAULT_FROM_EMAIL="alerts@example.test",
        ):
            sent = send_offer_summaries(
                [
                    OfferChange(
                        brand_id=brand.pk,
                        brand_name=brand.name,
                        offer_id=1,
                        change_type="new",
                        categories=(),
                    )
                ]
            )

        self.assertEqual(sent, 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["active@example.test"])


class NotificationSnoozeAPITests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="snooze-user",
            email="snooze@example.test",
            password="test-password",
        )
        self.client.force_authenticate(user=self.user)
        self.url = reverse("notification-snooze")

    def test_snooze_for_duration_and_resume(self):
        before = timezone.now()
        response = self.client.patch(
            self.url,
            {"duration_minutes": 480},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.notifications_paused_until)
        self.assertGreaterEqual(
            self.user.notifications_paused_until,
            before + timedelta(minutes=479),
        )

        resume = self.client.delete(self.url)
        self.assertEqual(resume.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.notifications_paused_until)

    def test_rejects_invalid_duration(self):
        response = self.client.patch(
            self.url,
            {"duration_minutes": 0},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        response = self.client.patch(
            self.url,
            {"duration_minutes": 60},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)