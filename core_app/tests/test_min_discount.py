from decimal import Decimal

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from core_app.models import Brand, BrandSubscription, FavoriteOffer, Offer, User
from core_app.preferences import effective_min_discount, passes_min_discount


class MinDiscountHelperTests(APITestCase):
    def test_brand_value_wins_over_user_default(self):
        self.assertEqual(effective_min_discount(30, 10), 30)
        self.assertEqual(effective_min_discount(None, 10), 10)
        self.assertIsNone(effective_min_discount(None, None))
        self.assertIsNone(effective_min_discount(0, None))

    def test_offers_without_discount_always_pass(self):
        self.assertTrue(passes_min_discount(None, 50))
        self.assertTrue(passes_min_discount(Decimal("50.00"), 50))
        self.assertFalse(passes_min_discount(Decimal("49.99"), 50))
        self.assertTrue(passes_min_discount(Decimal("5"), None))


class MinDiscountTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="threshold", email="threshold@example.com", password="test-password"
        )
        self.kfc = Brand.objects.create(name="KFC", official_website="https://kfc.ro")
        self.sport = Brand.objects.create(name="Intersport", official_website="https://intersport.ro")
        self.kfc_sub = BrandSubscription.objects.create(user=self.user, brand=self.kfc)
        self.sport_sub = BrandSubscription.objects.create(user=self.user, brand=self.sport)
        self.kfc_small = self.offer(self.kfc, "KFC mic", "10")
        self.kfc_big = self.offer(self.kfc, "KFC mare", "40")
        self.kfc_none = self.offer(self.kfc, "KFC fara reducere", None)
        self.sport_small = self.offer(self.sport, "Sport mic", "20")
        self.sport_big = self.offer(self.sport, "Sport mare", "60")
        self.client.force_authenticate(user=self.user)

    def offer(self, brand, title, discount):
        return Offer.objects.create(
            brand=brand,
            title=title,
            discount_percentage=Decimal(discount) if discount is not None else None,
        )

    def titles(self):
        response = self.client.get(reverse("my-offers"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return {item["title"] for item in response.data}

    def set_default(self, value):
        return self.client.patch(
            reverse("offer-settings"), {"min_discount_percentage": value}, format="json"
        )

    def set_brand(self, brand, value):
        return self.client.patch(
            reverse("brand-subscription-discount", args=[brand.id]),
            {"min_discount_percentage": value},
            format="json",
        )

    def test_no_threshold_shows_everything(self):
        self.assertEqual(len(self.titles()), 5)

    def test_default_threshold_hides_small_discounts_but_keeps_offers_without_one(self):
        self.assertEqual(self.set_default(30).status_code, status.HTTP_200_OK)

        self.assertEqual(
            self.titles(), {"KFC mare", "KFC fara reducere", "Sport mare"}
        )

    def test_threshold_is_inclusive(self):
        self.set_default(40)

        self.assertIn("KFC mare", self.titles())

    def test_brand_threshold_overrides_default(self):
        self.set_default(50)
        self.set_brand(self.kfc, 10)

        self.assertEqual(
            self.titles(),
            {"KFC mic", "KFC mare", "KFC fara reducere", "Sport mare"},
        )

    def test_brand_threshold_applies_without_default(self):
        self.set_brand(self.sport, 30)

        self.assertEqual(
            self.titles(),
            {"KFC mic", "KFC mare", "KFC fara reducere", "Sport mare"},
        )

    def test_clearing_brand_threshold_falls_back_to_default(self):
        self.set_default(30)
        self.set_brand(self.kfc, 0)
        self.set_brand(self.kfc, None)

        self.assertNotIn("KFC mic", self.titles())

    def test_clearing_default_shows_everything_again(self):
        self.set_default(30)
        self.set_default(None)

        self.assertEqual(len(self.titles()), 5)

    def test_favorite_brand_feed_uses_threshold(self):
        self.sport_sub.is_favorite = True
        self.sport_sub.save()
        self.set_default(30)

        response = self.client.get(reverse("favorite-offers"))

        self.assertEqual([item["title"] for item in response.data["results"]], ["Sport mare"])

    def test_saved_favorite_offers_ignore_threshold(self):
        FavoriteOffer.objects.create(user=self.user, offer=self.kfc_small)
        self.set_default(50)

        response = self.client.get(reverse("favorite-offer-list"))

        self.assertEqual([item["title"] for item in response.data["results"]], ["KFC mic"])

    def test_threshold_is_per_user(self):
        other = User.objects.create_user(
            username="other-threshold", email="other-threshold@example.com", password="test-password"
        )
        BrandSubscription.objects.create(user=other, brand=self.kfc)
        self.set_default(50)

        self.client.force_authenticate(user=other)

        self.assertEqual(len(self.titles()), 3)

    def test_settings_are_exposed_to_the_client(self):
        self.set_default(20)
        self.set_brand(self.kfc, 40)

        me = self.client.get("/api/auth/me/")
        subscriptions = self.client.get(reverse("brand-subscription-list"))

        self.assertEqual(me.data["min_discount_percentage"], 20)
        by_brand = {item["brand"]["name"]: item for item in subscriptions.data}
        self.assertEqual(by_brand["KFC"]["min_discount_percentage"], 40)
        self.assertIsNone(by_brand["Intersport"]["min_discount_percentage"])

    def test_rejects_out_of_range_values(self):
        for value in (-1, 101, "abc"):
            self.assertEqual(self.set_default(value).status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(self.set_brand(self.kfc, value).status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_set_threshold_for_unsubscribed_brand(self):
        other_brand = Brand.objects.create(name="Altex", official_website="https://altex.ro")

        self.assertEqual(self.set_brand(other_brand, 10).status_code, status.HTTP_404_NOT_FOUND)

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)

        self.assertEqual(self.set_default(10).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.set_brand(self.kfc, 10).status_code, status.HTTP_401_UNAUTHORIZED)
