import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import stripe
from django.conf import settings
from django.db import close_old_connections, connections
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from .models import Booking, Genre, Language, Movie, SeatHold, Show, Theater
from .tasks import expire_seat_holds, refund_late_payment


class CustomerAuthTests(TestCase):
    email = "movie.fan@example.com"
    password = "Violet-Seat-Booking-6!"

    def post_json(self, path, payload, client=None, **extra):
        return (client or self.client).post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
            **extra,
        )

    def test_registration_signs_in_and_rejects_duplicate_email(self):
        response = self.post_json(
            "/api/auth/register",
            {"email":self.email.upper(), "password":self.password},
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["email"], self.email)
        self.assertTrue(self.client.session.get("_auth_user_id"))
        auth_status = self.client.get("/api/auth/status").json()
        self.assertTrue(auth_status["authenticated"])
        self.assertEqual(auth_status["email"], self.email)
        self.assertTrue(auth_status["csrfToken"])

        logout = self.client.post("/api/auth/logout")
        self.assertEqual(logout.status_code, 200)
        self.assertFalse(self.client.get("/api/auth/status").json()["authenticated"])

        duplicate = self.post_json(
            "/api/auth/register",
            {"email":self.email, "password":self.password},
        )
        self.assertEqual(duplicate.status_code, 409)

    def test_login_rejects_wrong_password_and_staff_accounts(self):
        from django.contrib.auth.models import User

        User.objects.create_user(username=self.email, email=self.email, password=self.password)
        wrong_password = self.post_json(
            "/api/auth/login",
            {"email":self.email, "password":"incorrect-password"},
        )
        self.assertEqual(wrong_password.status_code, 401)

        valid_login = self.post_json(
            "/api/auth/login",
            {"email":self.email, "password":self.password},
        )
        self.assertEqual(valid_login.status_code, 200)
        self.assertEqual(valid_login.json()["email"], self.email)

        staff_email = "admin@example.com"
        User.objects.create_user(
            username=staff_email,
            email=staff_email,
            password=self.password,
            is_staff=True,
        )
        staff_client = Client()
        staff_login = self.post_json(
            "/api/auth/login",
            {"email":staff_email, "password":self.password},
            client=staff_client,
        )
        self.assertEqual(staff_login.status_code, 401)

    def test_customer_auth_requires_a_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        payload = {"email":self.email, "password":self.password}
        rejected = self.post_json("/api/auth/register", payload, client=client)
        self.assertEqual(rejected.status_code, 403)

        status = client.get("/api/auth/status")
        csrf_token = status.json()["csrfToken"]
        self.assertTrue(csrf_token)
        self.assertTrue(status.cookies["csrftoken"]["httponly"])
        accepted = self.post_json(
            "/api/auth/register",
            payload,
            client=client,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(accepted.status_code, 201)


class CeleryScheduleTests(SimpleTestCase):
    def test_expiry_schedule_uses_registered_task_name(self):
        self.assertEqual(
            settings.CELERY_BEAT_SCHEDULE["expire-seat-holds"]["task"],
            expire_seat_holds.name,
        )


class MovieFilteringTests(TestCase):
    def setUp(self):
        self.drama = Genre.objects.create(name="Drama")
        self.comedy = Genre.objects.create(name="Comedy")
        self.horror = Genre.objects.create(name="Horror")
        self.empty_genre = Genre.objects.create(name="Documentary")
        self.english = Language.objects.create(name="English")
        self.hindi = Language.objects.create(name="Hindi")
        self.empty_language = Language.objects.create(name="Tamil")

        self.shared_movie = Movie.objects.create(title="Shared story")
        self.shared_movie.genres.set([self.drama, self.comedy])
        self.shared_movie.languages.add(self.english)

        self.hindi_drama = Movie.objects.create(title="Hindi story")
        self.hindi_drama.genres.add(self.drama)
        self.hindi_drama.languages.add(self.hindi)

        self.english_horror = Movie.objects.create(title="English fright")
        self.english_horror.genres.add(self.horror)
        self.english_horror.languages.add(self.english)

    def test_multi_select_is_or_within_facets_and_and_across_facets(self):
        response = self.client.get(
            "/api/movies",
            {"genres": "Drama,Comedy", "languages": "English"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 1)
        self.assertEqual(response.json()["movies"][0]["id"], str(self.shared_movie.id))

    def test_facets_count_other_filters_and_include_zero_options(self):
        response = self.client.get(
            "/api/movies",
            {"genres": "Drama", "languages": "English"},
        )

        self.assertEqual(response.status_code, 200)
        facets = response.json()["facets"]
        self.assertEqual(
            facets["genres"],
            [
                {"name": "Comedy", "count": 1},
                {"name": "Documentary", "count": 0},
                {"name": "Drama", "count": 1},
                {"name": "Horror", "count": 1},
            ],
        )
        self.assertEqual(
            facets["languages"],
            [
                {"name": "English", "count": 1},
                {"name": "Hindi", "count": 1},
                {"name": "Tamil", "count": 0},
            ],
        )

    def test_sort_and_pagination_apply_after_filtering(self):
        response = self.client.get(
            "/api/movies",
            {"genres": "Drama", "sort": "title", "limit": "1", "page": "2"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["pages"], 2)
        self.assertEqual(payload["movies"][0]["title"], "Shared story")


@override_settings(
    STRIPE_SECRET_KEY="sk_test_configured",
    STRIPE_PUBLISHABLE_KEY="pk_test_configured",
    STRIPE_WEBHOOK_SECRET="whsec_test_configured",
    CACHES={"default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}},
)
class BookingPaymentTests(TestCase):
    def setUp(self):
        movie = Movie.objects.create(title="Payment test")
        theater = Theater.objects.create(name="Test theater",address="Bengaluru")
        self.show = Show.objects.create(
            movie=movie,
            theater=theater,
            starts_at=timezone.now()+timedelta(hours=3),
            seat_count=80,
            seat_price_cents=24000,
        )

    def post_json(self,path,payload,**extra):
        return self.client.post(path,data=json.dumps(payload),content_type="application/json",**extra)

    def booking_payload(self,seats=("A1",)):
        return {"showId":str(self.show.id),"seats":list(seats),"email":"fan@example.com"}

    def test_booking_request_replays_payment_intent_and_rejects_key_reuse(self):
        key = "a236b2a1-ef14-4a2d-b80b-35e75d87b87c"
        intent = SimpleNamespace(id="pi_idempotent",client_secret="pi_secret",status="requires_payment_method")
        with patch("movies.views.stripe.PaymentIntent.create",return_value=intent) as create_intent, \
             patch("movies.views.stripe.PaymentIntent.retrieve",return_value=intent) as retrieve_intent:
            first = self.post_json("/api/bookings",self.booking_payload(("A1","A2")),HTTP_IDEMPOTENCY_KEY=key)
            replay = self.post_json("/api/bookings",self.booking_payload(("A2","A1")),HTTP_IDEMPOTENCY_KEY=key)
            conflict = self.post_json("/api/bookings",self.booking_payload(("A3",)),HTTP_IDEMPOTENCY_KEY=key)

        self.assertEqual(first.status_code,200)
        self.assertEqual(replay.status_code,200)
        self.assertEqual(first.json()["bookingId"],replay.json()["bookingId"])
        self.assertEqual(first.json()["clientSecret"],replay.json()["clientSecret"])
        self.assertEqual(conflict.status_code,409)
        self.assertEqual(create_intent.call_count,1)
        retrieve_intent.assert_called_once_with("pi_idempotent")
        self.assertEqual(Booking.objects.count(),1)
        self.assertEqual(SeatHold.objects.count(),2)

    def test_stripe_timeout_can_retry_the_same_pending_reservation(self):
        key = "85cd8927-3afb-4ab3-a625-882505e8a263"
        intent = SimpleNamespace(id="pi_after_timeout",client_secret="pi_secret",status="requires_payment_method")
        with patch(
            "movies.views.stripe.PaymentIntent.create",
            side_effect=[stripe.error.APIConnectionError("temporary timeout"),intent],
        ) as create_intent:
            first = self.post_json("/api/bookings",self.booking_payload(),HTTP_IDEMPOTENCY_KEY=key)
            retry = self.post_json("/api/bookings",self.booking_payload(),HTTP_IDEMPOTENCY_KEY=key)

        self.assertEqual(first.status_code,502)
        self.assertEqual(retry.status_code,200)
        self.assertEqual(Booking.objects.get().status,Booking.Status.PENDING)
        self.assertEqual(SeatHold.objects.count(),1)
        self.assertEqual(
            [call.kwargs["idempotency_key"] for call in create_intent.call_args_list],
            [f"booking:{retry.json()['bookingId']}"]*2,
        )

    def test_seat_labels_must_fit_the_actual_seat_map(self):
        for seat in ("A11","I1","ZZ1"):
            response = self.post_json(
                "/api/bookings",
                self.booking_payload((seat,)),
                HTTP_IDEMPOTENCY_KEY="fe60d732-cd0a-455b-a119-87b6b5617f1a",
            )
            self.assertEqual(response.status_code,400,seat)
        self.assertEqual(Booking.objects.count(),0)

    def test_cancel_releases_holds_and_cancels_the_payment_intent(self):
        intent = SimpleNamespace(id="pi_to_cancel",client_secret="pi_secret",status="requires_payment_method")
        with patch("movies.views.stripe.PaymentIntent.create",return_value=intent):
            created = self.post_json(
                "/api/bookings",
                self.booking_payload(),
                HTTP_IDEMPOTENCY_KEY="09d743ad-e580-4464-bf1a-26eb0f4e3d3f",
            )
        booking_id = created.json()["bookingId"]
        with patch("movies.views.stripe.PaymentIntent.cancel",return_value=SimpleNamespace(status="canceled")) as cancel_intent:
            response = self.post_json(
                f"/api/bookings/{booking_id}/cancel",
                {"email":"fan@example.com"},
            )

        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()["status"],Booking.Status.CANCELLED)
        self.assertEqual(SeatHold.objects.filter(booking_id=booking_id).count(),0)
        cancel_intent.assert_called_once_with("pi_to_cancel",idempotency_key=f"cancel:{booking_id}")

    def test_webhook_checks_payment_details_and_refunds_late_success(self):
        booking = Booking.objects.create(
            show=self.show,
            user_id="fan@example.com",
            email="fan@example.com",
            status=Booking.Status.EXPIRED,
            payment_intent_id="pi_late",
            amount_cents=24000,
            seats_count=1,
        )
        event = {
            "id":"evt_late",
            "type":"payment_intent.succeeded",
            "data":{"object":{
                "id":"pi_late",
                "metadata":{"bookingId":str(booking.id)},
                "amount_received":24000,
                "currency":"inr",
                "latest_charge":"ch_late",
            }},
        }
        with patch("movies.views.stripe.Webhook.construct_event",return_value=event), \
             patch("movies.views.refund_late_payment.delay") as refund:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(
                    "/webhooks/stripe",
                    data=b"{}",
                    content_type="application/json",
                    HTTP_STRIPE_SIGNATURE="verified-by-test",
                )

        self.assertEqual(response.status_code,200)
        booking.refresh_from_db()
        self.assertEqual(booking.status,Booking.Status.EXPIRED)
        self.assertEqual(booking.payment_id,"ch_late")
        refund.assert_called_once_with("pi_late")

    def test_webhook_rejects_mismatched_amount_and_duplicate_success_does_not_repeat_email(self):
        booking = Booking.objects.create(
            show=self.show,
            user_id="fan@example.com",
            email="fan@example.com",
            status=Booking.Status.PENDING,
            payment_intent_id="pi_mismatch",
            amount_cents=24000,
            seats_count=1,
        )
        SeatHold.objects.create(
            show=self.show,
            seat_number="A1",
            user_id="fan@example.com",
            expires_at=timezone.now()+timedelta(minutes=2),
            booking=booking,
        )
        mismatch = {
            "id":"evt_mismatch",
            "type":"payment_intent.succeeded",
            "data":{"object":{
                "id":"pi_mismatch",
                "metadata":{"bookingId":str(booking.id)},
                "amount_received":12000,
                "currency":"inr",
                "latest_charge":"ch_mismatch",
            }},
        }
        with patch("movies.views.stripe.Webhook.construct_event",return_value=mismatch), \
             patch("movies.views.refund_late_payment.delay") as refund:
            with self.captureOnCommitCallbacks(execute=True):
                rejected_payment = self.client.post(
                    "/webhooks/stripe",
                    data=b"{}",
                    content_type="application/json",
                    HTTP_STRIPE_SIGNATURE="verified-by-test",
                )
        booking.refresh_from_db()
        self.assertEqual(rejected_payment.status_code,200)
        self.assertEqual(booking.status,Booking.Status.FAILED)
        self.assertEqual(SeatHold.objects.filter(booking=booking).count(),0)
        refund.assert_called_once_with("pi_mismatch")

        booking.status = Booking.Status.PENDING
        booking.payment_intent_id = "pi_valid"
        booking.save(update_fields=["status","payment_intent_id"])
        SeatHold.objects.create(
            show=self.show,
            seat_number="A1",
            user_id="fan@example.com",
            expires_at=timezone.now()+timedelta(minutes=2),
            booking=booking,
        )
        valid = {
            "id":"evt_valid",
            "type":"payment_intent.succeeded",
            "data":{"object":{
                "id":"pi_valid",
                "metadata":{"bookingId":str(booking.id)},
                "amount_received":24000,
                "currency":"inr",
                "latest_charge":"ch_valid",
            }},
        }
        with patch("movies.views.stripe.Webhook.construct_event",return_value=valid), \
             patch("movies.views.send_booking_confirmation.delay") as send_email:
            with self.captureOnCommitCallbacks(execute=True):
                first = self.client.post("/webhooks/stripe",data=b"{}",content_type="application/json",HTTP_STRIPE_SIGNATURE="verified-by-test")
                duplicate = self.client.post("/webhooks/stripe",data=b"{}",content_type="application/json",HTTP_STRIPE_SIGNATURE="verified-by-test")

        self.assertEqual(first.status_code,200)
        self.assertEqual(duplicate.status_code,200)
        booking.refresh_from_db()
        self.assertEqual(booking.status,Booking.Status.CONFIRMED)
        send_email.assert_called_once_with(str(booking.id))

    def test_webhook_rejects_mismatched_booking_metadata_and_currency(self):
        for suffix,metadata,currency in (
            ("metadata",{"bookingId":"another-booking"},"inr"),
            ("currency",{"bookingId":""},"usd"),
        ):
            booking = Booking.objects.create(
                show=self.show,
                user_id="fan@example.com",
                email="fan@example.com",
                status=Booking.Status.PENDING,
                payment_intent_id=f"pi_{suffix}",
                amount_cents=24000,
                seats_count=1,
            )
            if suffix == "currency":
                metadata["bookingId"] = str(booking.id)
            SeatHold.objects.create(
                show=self.show,
                seat_number="A1",
                user_id="fan@example.com",
                expires_at=timezone.now()+timedelta(minutes=2),
                booking=booking,
            )
            event = {
                "id":f"evt_{suffix}",
                "type":"payment_intent.succeeded",
                "data":{"object":{
                    "id":f"pi_{suffix}",
                    "metadata":metadata,
                    "amount_received":24000,
                    "currency":currency,
                    "latest_charge":f"ch_{suffix}",
                }},
            }
            with patch("movies.views.stripe.Webhook.construct_event",return_value=event), \
                 patch("movies.views.refund_late_payment.delay") as refund:
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.post(
                        "/webhooks/stripe",
                        data=b"{}",
                        content_type="application/json",
                        HTTP_STRIPE_SIGNATURE="verified-by-test",
                    )
            booking.refresh_from_db()
            self.assertEqual(response.status_code,200)
            self.assertEqual(booking.status,Booking.Status.FAILED)
            refund.assert_called_once_with(f"pi_{suffix}")

    def test_webhook_rejects_invalid_signatures(self):
        response = self.client.post(
            "/webhooks/stripe",
            data=b"{}",
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="invalid",
        )
        self.assertEqual(response.status_code,400)


@override_settings(
    STRIPE_SECRET_KEY="sk_test_configured",
    STRIPE_PUBLISHABLE_KEY="pk_test_configured",
    STRIPE_WEBHOOK_SECRET="whsec_test_configured",
    CACHES={"default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}},
)
class ConcurrentSeatReservationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        movie = Movie.objects.create(title="Concurrent booking")
        theater = Theater.objects.create(name="Concurrent theater",address="Bengaluru")
        self.show = Show.objects.create(movie=movie,theater=theater,starts_at=timezone.now()+timedelta(hours=3))

    def test_simultaneous_requests_cannot_hold_the_same_seat(self):
        barrier = threading.Barrier(2)
        keys = [
            "3b18d4ca-cbce-438e-ae62-b587c84fcd49",
            "6b23d7e3-7db4-4528-9d82-9a9dc55d2bdd",
        ]
        def reserve(key):
            close_old_connections()
            try:
                client = Client()
                barrier.wait(timeout=10)
                response = client.post(
                    "/api/bookings",
                    data=json.dumps({"showId":str(self.show.id),"seats":["A1"],"email":"fan@example.com"}),
                    content_type="application/json",
                    HTTP_IDEMPOTENCY_KEY=key,
                )
                return response.status_code
            finally:
                connections.close_all()

        intent = SimpleNamespace(id="pi_concurrent",client_secret="pi_secret",status="requires_payment_method")
        with patch("movies.views.stripe.PaymentIntent.create",return_value=intent):
            with ThreadPoolExecutor(max_workers=2) as pool:
                statuses = list(pool.map(reserve,keys))

        self.assertEqual(sorted(statuses),[200,409])
        self.assertEqual(Booking.objects.count(),1)
        self.assertEqual(SeatHold.objects.filter(show=self.show,seat_number="A1").count(),1)


class AdminAnalyticsTests(TestCase):
    @override_settings(CACHES={"default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}})
    def test_analytics_requires_staff_and_excludes_future_shows_from_occupancy(self):
        from django.contrib.auth.models import User

        regular = User.objects.create_user(username="fan@example.com",password="Customer-pass-8!")
        admin = User.objects.create_user(username="admin@example.com",password="Admin-pass-8!",is_staff=True)
        rejected = self.client.post(
            "/api/admin/login",
            data=json.dumps({"email":regular.username,"password":"Customer-pass-8!"}),
            content_type="application/json",
        )
        self.assertEqual(rejected.status_code,401)
        login = self.client.post(
            "/api/admin/login",
            data=json.dumps({"email":admin.username,"password":"Admin-pass-8!"}),
            content_type="application/json",
        )
        self.assertEqual(login.status_code,200)
        token = login.json()["token"]

        movie = Movie.objects.create(title="Analytics movie")
        theater = Theater.objects.create(name="Analytics theater",address="Bengaluru")
        past_show = Show.objects.create(movie=movie,theater=theater,starts_at=timezone.now()-timedelta(days=1),seat_count=10)
        future_show = Show.objects.create(movie=movie,theater=theater,starts_at=timezone.now()+timedelta(days=1),seat_count=90)
        past_booking = Booking.objects.create(show=past_show,user_id="fan",email="fan@example.com",status=Booking.Status.CONFIRMED,amount_cents=24000,seats_count=1)
        SeatHold.objects.create(show=past_show,seat_number="A1",user_id="fan",expires_at=timezone.now(),booking=past_booking)
        Booking.objects.create(show=future_show,user_id="fan",email="fan@example.com",status=Booking.Status.CONFIRMED,amount_cents=24000,seats_count=1)

        analytics = self.client.get("/api/admin/analytics",HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(analytics.status_code,200)
        self.assertEqual(analytics.json()["theaters"][0]["occupancy_pct"],10.0)


class RefundIdempotencyTests(SimpleTestCase):
    @override_settings(STRIPE_SECRET_KEY="sk_test_configured")
    @patch("stripe.Refund.create")
    def test_refund_retries_use_a_payment_intent_scoped_key(self,create_refund):
        refund_late_payment.run("pi_refund","evt_one")
        refund_late_payment.run("pi_refund","evt_two")
        self.assertEqual(create_refund.call_count,2)
        self.assertEqual(
            [call.kwargs["idempotency_key"] for call in create_refund.call_args_list],
            ["late-refund:pi_refund","late-refund:pi_refund"],
        )
