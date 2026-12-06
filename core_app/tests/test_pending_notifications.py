from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from core_app.models import (
    Brand,
    BrandSubscription,
    KeywordAlert,
    Offer,
    PendingNotification,
    User,
)
from core_app.scraping.notifications import OfferChange, send_offer_summaries


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="alerts@example.test",
)
class NotificationTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="subscriber", email="subscriber@example.test", password="test-password"
        )
        self.kfc = Brand.objects.create(name="KFC", official_website="https://kfc.ro")
        self.sport = Brand.objects.create(name="Intersport", official_website="https://intersport.ro")
        self.kfc_sub = BrandSubscription.objects.create(user=self.user, brand=self.kfc)
        self.sport_sub = BrandSubscription.objects.create(user=self.user, brand=self.sport)

    def offer(self, brand, title, discount=None, **extra):
        return Offer.objects.create(
            brand=brand,
            title=title,
            discount_percentage=Decimal(discount) if discount is not None else None,
            **extra,
        )

    def change(self, offer, change_type="new"):
        return OfferChange(
            brand_id=offer.brand_id,
            brand_name=offer.brand.name,
            offer_id=offer.pk,
            change_type=change_type,
            categories=(),
        )

    def send(self, *offers, change_type="new"):
        return send_offer_summaries([self.change(offer, change_type) for offer in offers])

    def pause(self, days=1):
        self.user.notifications_paused_until = timezone.now() + timedelta(days=days)
        self.user.save(update_fields=["notifications_paused_until"])

    def end_pause(self):
        self.user.notifications_paused_until = timezone.now() - timedelta(minutes=1)
        self.user.save(update_fields=["notifications_paused_until"])


class DiscountThresholdInEmailTests(NotificationTestCase):
    def test_counts_only_offers_that_reach_the_default_threshold(self):
        self.user.min_discount_percentage = 30
        self.user.save()
        small = self.offer(self.kfc, "Mic", "10")
        big = self.offer(self.kfc, "Mare", "40")

        sent = self.send(small, big)

        self.assertEqual(sent, 1)
        self.assertIn("Total: 1 ofertă nouă", mail.outbox[0].body)

    def test_offers_without_a_discount_are_still_counted(self):
        self.user.min_discount_percentage = 50
        self.user.save()
        plain = self.offer(self.kfc, "Fara reducere")

        self.assertEqual(self.send(plain), 1)
        self.assertIn("Total: 1 ofertă nouă", mail.outbox[0].body)

    def test_no_email_when_every_offer_is_below_the_threshold(self):
        self.user.min_discount_percentage = 30
        self.user.save()

        self.assertEqual(self.send(self.offer(self.kfc, "Mic", "10")), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_brand_threshold_overrides_the_default(self):
        self.user.min_discount_percentage = 50
        self.user.save()
        self.kfc_sub.min_discount_percentage = 10
        self.kfc_sub.save()
        kfc_offer = self.offer(self.kfc, "KFC mic", "15")
        sport_offer = self.offer(self.sport, "Sport mic", "15")

        self.send(kfc_offer, sport_offer)

        body = mail.outbox[0].body
        self.assertIn("KFC", body)
        self.assertNotIn("Intersport", body)

    def test_brand_without_threshold_ignores_the_default(self):
        self.user.min_discount_percentage = 50
        self.user.save()
        self.kfc_sub.min_discount_percentage = 0
        self.kfc_sub.save()

        self.assertEqual(self.send(self.offer(self.kfc, "KFC mic", "5")), 1)

    def test_keyword_alerts_ignore_the_threshold(self):
        self.user.min_discount_percentage = 50
        self.user.save()
        self.kfc_sub.delete()
        KeywordAlert.objects.create(user=self.user, keyword="pizza")
        offer = self.offer(self.kfc, "Pizza gratis", "5")

        self.assertEqual(self.send(offer), 1)
        self.assertIn("pizza", mail.outbox[0].body)


class PausedNotificationTests(NotificationTestCase):
    def test_offers_found_during_a_pause_are_queued_without_an_email(self):
        self.pause()
        offer = self.offer(self.kfc, "Oferta")

        sent = self.send(offer)

        self.assertEqual(sent, 0)
        self.assertEqual(len(mail.outbox), 0)
        queued = PendingNotification.objects.get()
        self.assertEqual((queued.user, queued.offer, queued.change_type), (self.user, offer, "new"))

    def test_queued_offers_are_sent_once_the_pause_is_over(self):
        self.pause()
        self.send(self.offer(self.kfc, "Prima"), self.offer(self.sport, "A doua"))
        self.end_pause()

        sent = send_offer_summaries([])

        self.assertEqual(sent, 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertIn("KFC", mail.outbox[0].body)
        self.assertIn("Intersport", mail.outbox[0].body)
        self.assertEqual(PendingNotification.objects.count(), 0)

    def test_nothing_is_sent_while_the_pause_is_still_active(self):
        self.pause()
        self.send(self.offer(self.kfc, "Oferta"))

        self.assertEqual(send_offer_summaries([]), 0)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(PendingNotification.objects.count(), 1)

    def test_resuming_early_sends_the_queue(self):
        self.pause()
        self.send(self.offer(self.kfc, "Oferta"))
        self.user.notifications_paused_until = None
        self.user.save()

        self.assertEqual(send_offer_summaries([]), 1)

    def test_queue_and_new_offers_go_in_one_email(self):
        self.pause()
        self.send(self.offer(self.kfc, "Din pauza"))
        self.end_pause()

        sent = self.send(self.offer(self.kfc, "Noua"))

        self.assertEqual(sent, 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Total: 2 oferte noi", mail.outbox[0].body)

    def test_an_offer_is_queued_once_and_stays_new(self):
        self.pause()
        offer = self.offer(self.kfc, "Oferta")
        self.send(offer, change_type="improved")
        self.send(offer, change_type="new")
        self.send(offer, change_type="improved")

        queued = PendingNotification.objects.get()
        self.assertEqual(queued.change_type, "new")

    def test_threshold_is_applied_when_the_queue_is_sent(self):
        self.pause()
        self.send(self.offer(self.kfc, "Mic", "10"), self.offer(self.kfc, "Mare", "40"))
        self.user.min_discount_percentage = 30
        self.user.save()
        self.end_pause()

        send_offer_summaries([])

        self.assertIn("Total: 1 ofertă nouă", mail.outbox[0].body)

    def test_no_email_when_the_queue_no_longer_passes_the_threshold(self):
        self.pause()
        self.send(self.offer(self.kfc, "Mic", "10"))
        self.user.min_discount_percentage = 30
        self.user.save()
        self.end_pause()

        self.assertEqual(send_offer_summaries([]), 0)
        self.assertEqual(PendingNotification.objects.count(), 0)

    def test_expired_offers_are_left_out(self):
        self.pause()
        expired = self.offer(self.kfc, "Expirata")
        self.send(expired, self.offer(self.sport, "Valabila"))
        Offer.objects.filter(pk=expired.pk).update(valid_until=timezone.now() - timedelta(hours=1))
        self.end_pause()

        send_offer_summaries([])

        body = mail.outbox[0].body
        self.assertIn("Intersport", body)
        self.assertNotIn("KFC", body)

    def test_unsubscribed_brands_are_not_queued(self):
        self.pause()
        other = Brand.objects.create(name="Altex", official_website="https://altex.ro")

        self.send(self.offer(other, "Oferta"))

        self.assertEqual(PendingNotification.objects.count(), 0)

    def test_brand_unsubscribed_during_the_pause_is_not_reported(self):
        self.pause()
        self.send(self.offer(self.kfc, "Oferta"))
        self.kfc_sub.delete()
        self.end_pause()

        self.assertEqual(send_offer_summaries([]), 0)
        self.assertEqual(PendingNotification.objects.count(), 0)

    def test_keyword_matches_are_queued_too(self):
        self.pause()
        self.kfc_sub.delete()
        self.sport_sub.delete()
        KeywordAlert.objects.create(user=self.user, keyword="pizza")
        self.send(self.offer(self.kfc, "Pizza noua"))
        self.end_pause()

        send_offer_summaries([])

        self.assertIn("pizza", mail.outbox[0].body)

    def test_failed_delivery_keeps_the_queue_for_the_next_run(self):
        self.pause()
        self.send(self.offer(self.kfc, "Oferta"))
        self.end_pause()

        with mock.patch(
            "core_app.scraping.notifications.send_mail", side_effect=OSError("smtp down")
        ):
            self.assertEqual(send_offer_summaries([]), 0)
        self.assertEqual(PendingNotification.objects.count(), 1)

        self.assertEqual(send_offer_summaries([]), 1)
        self.assertEqual(PendingNotification.objects.count(), 0)

    def test_old_queue_entries_are_discarded(self):
        self.pause()
        self.send(self.offer(self.kfc, "Veche"))
        PendingNotification.objects.update(created_at=timezone.now() - timedelta(days=31))
        self.end_pause()

        self.assertEqual(send_offer_summaries([]), 0)
        self.assertEqual(PendingNotification.objects.count(), 0)

    def test_only_the_paused_user_is_queued(self):
        other = User.objects.create_user(
            username="other", email="other@example.test", password="test-password"
        )
        BrandSubscription.objects.create(user=other, brand=self.kfc)
        self.pause()

        sent = self.send(self.offer(self.kfc, "Oferta"))

        self.assertEqual(sent, 1)
        self.assertEqual(mail.outbox[0].to, [other.email])
        self.assertEqual(PendingNotification.objects.get().user, self.user)
