import hashlib
import json
import logging
import re
import uuid
from pathlib import Path
from datetime import timedelta
from urllib.parse import urlencode, urlparse, parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

import jwt
import stripe
from django.conf import settings
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Q, Sum
from django.db import connection
from django.db.models.functions import ExtractHour, TruncDate, Lower
from django.http import JsonResponse, HttpResponse, FileResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from .models import Booking, Genre, Language, MailFailure, Movie, SeatHold, Show, Theater, WebhookEvent
from .serializers import movie_data
from .tasks import refund_late_payment, send_booking_confirmation
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger("reel")
stripe.api_key = settings.STRIPE_SECRET_KEY

def frontend(request):
    index=Path(settings.BASE_DIR)/"dist"/"index.html"
    if not index.exists(): return HttpResponse("Build the frontend with npm run build.",status=503)
    return FileResponse(index.open("rb"),content_type="text/html; charset=utf-8")

@require_GET
def runtime_config(request):
    body="window.__REEL_CONFIG__={stripePublishableKey:"+json.dumps(settings.STRIPE_PUBLISHABLE_KEY)+"};"
    response=HttpResponse(body,content_type="application/javascript; charset=utf-8")
    response["Cache-Control"]="no-store"
    return response

def json_body(request):
    try: return json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError): return None

@require_GET
def health(request):
    from django.db import connection
    try:
        with connection.cursor() as cursor: cursor.execute("SELECT 1")
        cache.set("health", "ok", 5)
        return JsonResponse({"status":"ok"})
    except Exception: return JsonResponse({"status":"unavailable"}, status=503)

@require_GET
@ensure_csrf_cookie
def customer_auth_status(request):
    user = request.user
    authenticated = user.is_authenticated and user.is_active and not user.is_staff
    return JsonResponse({
        "authenticated": authenticated,
        "email": user.email if authenticated else "",
        "csrfToken": get_token(request),
    })

@require_POST
@ratelimit(key="ip", rate="10/5m", method="POST", block=True)
def customer_register(request):
    body = json_body(request)
    if not isinstance(body, dict):
        return JsonResponse({"error":"Invalid email or password"}, status=400)
    email = body.get("email", "")
    password = body.get("password", "")
    if not isinstance(email, str) or not isinstance(password, str):
        return JsonResponse({"error":"Invalid email or password"}, status=400)
    email = email.strip().lower()
    if not email or len(email) > 150:
        return JsonResponse({"error":"Enter a valid email address"}, status=400)
    try:
        validate_email(email)
    except ValidationError:
        return JsonResponse({"error":"Enter a valid email address"}, status=400)

    user = User(username=email, email=email)
    try:
        validate_password(password, user)
    except ValidationError as error:
        return JsonResponse({"error":" ".join(error.messages)}, status=400)

    try:
        with transaction.atomic():
            if User.objects.filter(Q(username__iexact=email) | Q(email__iexact=email)).exists():
                return JsonResponse({"error":"An account with this email already exists"}, status=409)
            user = User.objects.create_user(username=email, email=email, password=password)
    except IntegrityError:
        return JsonResponse({"error":"An account with this email already exists"}, status=409)

    auth_login(request, user)
    return JsonResponse({"email":user.email, "csrfToken":get_token(request)}, status=201)

@require_POST
@ratelimit(key="ip", rate="10/5m", method="POST", block=True)
def customer_login(request):
    body = json_body(request)
    if not isinstance(body, dict):
        return JsonResponse({"error":"Invalid email or password"}, status=401)
    email = body.get("email", "")
    password = body.get("password", "")
    if not isinstance(email, str) or not isinstance(password, str):
        return JsonResponse({"error":"Invalid email or password"}, status=401)
    email = email.strip().lower()
    user = authenticate(request, username=email, password=password)
    if not user or not user.is_active or user.is_staff:
        return JsonResponse({"error":"Invalid email or password"}, status=401)
    auth_login(request, user)
    return JsonResponse({"email":user.email, "csrfToken":get_token(request)})

@require_POST
@ratelimit(key="ip", rate="10/5m", method="POST", block=True)
def customer_logout(request):
    if request.user.is_authenticated and not request.user.is_staff:
        auth_logout(request)
    return JsonResponse({"status":"ok", "csrfToken":get_token(request)})

def filtered_movies(params, *, skip=None):
    qs = Movie.objects.all().prefetch_related("genres", "languages")
    genres = [value for item in params.getlist("genres") for value in item.split(",")]
    languages = [value for item in params.getlist("languages") for value in item.split(",")]
    genres = [x.strip()[:40] for x in genres if x.strip()][:20]
    languages = [x.strip()[:40] for x in languages if x.strip()][:20]
    q = params.get("q", "").strip()[:100]
    if skip != "genre" and genres:
        qs = qs.filter(Exists(Genre.objects.filter(movies=OuterRef("pk"), name__in=genres)))
    if skip != "language" and languages:
        qs = qs.filter(Exists(Language.objects.filter(movies=OuterRef("pk"), name__in=languages)))
    if q:
        qs = qs.alias(title_folded=Lower("title"), synopsis_folded=Lower("synopsis"))
        if len(q) < 3: qs = qs.filter(title_folded__startswith=q.lower())
        else: qs = qs.filter(Q(title_folded__contains=q.lower()) | Q(synopsis_folded__contains=q.lower()))
    return qs

@require_GET
def movie_list(request):
    base = filtered_movies(request.GET)
    try: page_number = min(max(int(request.GET.get("page", "1")), 1), 100_000)
    except ValueError: page_number = 1
    try: per_page = min(max(int(request.GET.get("limit", "12")), 1), 48)
    except ValueError: per_page = 12
    order_by = {"newest":"-release_date", "rating":"-rating", "title":"title"}.get(request.GET.get("sort"), "-release_date")
    # id is a stable tie-breaker so page boundaries do not shuffle between requests.
    order = [order_by, "id"]
    paginator = Paginator(base.order_by(*order), per_page)
    page_obj = paginator.get_page(page_number)
    genres_only = filtered_movies(request.GET, skip="genre")
    languages_only = filtered_movies(request.GET, skip="language")
    genre_facets = Genre.objects.annotate(
        count=Count("movies", filter=Q(movies__in=genres_only), distinct=True)
    ).order_by("name").values("name", "count")
    language_facets = Language.objects.annotate(
        count=Count("movies", filter=Q(movies__in=languages_only), distinct=True)
    ).order_by("name").values("name", "count")
    return JsonResponse({
        "movies":[movie_data(movie) for movie in page_obj.object_list],
        "total":paginator.count,"page":page_obj.number,"limit":per_page,"pages":paginator.num_pages,
        "facets":{"genres":list(genre_facets),"languages":list(language_facets)},
    })

@require_GET
def movie_detail(request, movie_id):
    try: movie = Movie.objects.prefetch_related("genres", "languages").get(pk=movie_id)
    except Movie.DoesNotExist: return JsonResponse({"error":"Movie not found"}, status=404)
    return JsonResponse(movie_data(movie))

@require_GET
def trailer(request, movie_id):
    movie = Movie.objects.filter(pk=movie_id).only("trailer_url").first()
    if not movie or not movie.trailer_url: return JsonResponse({"error":"Trailer unavailable"}, status=404)
    try:
        parsed = urlparse(movie.trailer_url)
        if parsed.scheme != "https" or parsed.hostname not in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtube-nocookie.com"}:
            raise ValueError("Unsupported trailer host")
        video_id = parsed.path.lstrip("/").split("/")[0] if parsed.hostname.endswith("youtu.be") else parse_qs(parsed.query).get("v", [""])[0]
        if not video_id and "/embed/" in parsed.path: video_id = parsed.path.split("/embed/", 1)[1].split("/", 1)[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id): raise ValueError("Invalid video ID")
        key = f"youtube:availability:{video_id}"
        available = cache.get(key)
        if available is False: return JsonResponse({"error":"Trailer unavailable"}, status=404)
        if available is None:
            check_url = "https://www.youtube.com/oembed?" + urlencode({"url":f"https://www.youtube.com/watch?v={video_id}","format":"json"})
            try:
                with urlopen(Request(check_url, headers={"User-Agent":"ReelMovieCatalog/1.0"}), timeout=3) as response:
                    if response.status != 200: raise ValueError("Trailer not published")
            except (HTTPError, URLError, TimeoutError, OSError):
                cache.set(key, False, 300)
                return JsonResponse({"error":"Trailer unavailable"}, status=404)
            cache.set(key, True, 300)
        return JsonResponse({"embedUrl":f"https://www.youtube-nocookie.com/embed/{video_id}","title":"Movie trailer"})
    except (ValueError, TypeError): return JsonResponse({"error":"Trailer unavailable"}, status=404)

@require_GET
def show_list(request):
    movie_id = request.GET.get("movieId")
    rows = Show.objects.filter(movie_id=movie_id, starts_at__gt=timezone.now()).select_related("theater").order_by("starts_at")[:30]
    return JsonResponse([{"id":str(s.id),"starts_at":s.starts_at.isoformat(),"seat_count":s.seat_count,"seat_price_cents":s.seat_price_cents,"theater":s.theater.name,"address":s.theater.address} for s in rows], safe=False)

def _seat_number_index(seat_number):
    match = re.fullmatch(r"([A-Z]+)(\d+)", seat_number)
    if not match:
        return None
    row_label, column_text = match.groups()
    row = 0
    for character in row_label:
        row = row * 26 + ord(character) - ord("A") + 1
    column = int(column_text)
    if column < 1 or column > 10:
        return None
    return (row - 1) * 10 + column

def _payment_is_configured():
    return bool(settings.STRIPE_SECRET_KEY and settings.STRIPE_PUBLISHABLE_KEY and settings.STRIPE_WEBHOOK_SECRET)

def _start_payment_for_booking(booking):
    return stripe.PaymentIntent.create(
        amount=booking.amount_cents,
        currency="inr",
        automatic_payment_methods={"enabled": True},
        receipt_email=booking.email,
        metadata={"bookingId": str(booking.id)},
        description=f"Movie tickets · {booking.id}",
        idempotency_key=f"booking:{booking.id}",
        max_network_retries=2,
    )

def _payment_response_for_booking(booking, request_fingerprint):
    if booking.request_fingerprint != request_fingerprint:
        return JsonResponse({"error":"Idempotency key was already used for a different booking request."},status=409)
    if booking.status == Booking.Status.CONFIRMED:
        return JsonResponse({"bookingId":str(booking.id),"status":booking.status},status=200)
    if booking.status != Booking.Status.PENDING:
        return JsonResponse({"error":"This reservation is no longer available. Start a new booking."},status=409)
    now = timezone.now()
    if booking.seat_holds.filter(expires_at__gt=now).count() != booking.seats_count:
        with transaction.atomic():
            current = Booking.objects.select_for_update().filter(pk=booking.pk,status=Booking.Status.PENDING).first()
            if current:
                current.status = Booking.Status.EXPIRED
                current.save(update_fields=["status"])
                current.seat_holds.all().delete()
                transaction.on_commit(lambda sid=str(current.show_id): notify_seats(sid))
        return JsonResponse({"error":"The seat reservation expired. Start a new booking."},status=409)
    try:
        intent = stripe.PaymentIntent.retrieve(booking.payment_intent_id) if booking.payment_intent_id else _start_payment_for_booking(booking)
    except stripe.error.StripeError as exc:
        logger.warning("payment_intent_create_failed booking=%s reason=%s",booking.id,type(exc).__name__)
        return JsonResponse({"error":"Payment could not be started. Retry this booking to continue safely."},status=502)
    updated = Booking.objects.filter(pk=booking.pk,status=Booking.Status.PENDING).update(payment_intent_id=intent.id)
    if not updated:
        try:
            stripe.PaymentIntent.cancel(intent.id,idempotency_key=f"cancel:{booking.id}")
        except stripe.error.StripeError:
            logger.exception("payment_intent_cancel_after_booking_cancel_failed booking=%s",booking.id)
        return JsonResponse({"error":"This reservation was cancelled before payment started."},status=409)
    if intent.status == "canceled":
        return JsonResponse({"error":"This payment session was cancelled. Start a new booking."},status=409)
    expires_at = booking.created_at + timedelta(minutes=2)
    return JsonResponse({"bookingId":str(booking.id),"status":booking.status,"clientSecret":intent.client_secret,"expiresAt":expires_at.isoformat()},status=200)

@require_POST
@csrf_exempt
@ratelimit(key="ip",rate="12/5m",method="POST",block=True)
def create_booking(request):
    body = json_body(request)
    if not isinstance(body, dict): return JsonResponse({"error":"Invalid request"}, status=400)
    show_id, email = body.get("showId"), body.get("email", "")
    seats = body.get("seats")
    if not isinstance(show_id,str) or not re.fullmatch(r"[0-9a-fA-F-]{36}",show_id) or not isinstance(email,str) or len(email)>254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email) or not isinstance(seats,list) or not 1 <= len(seats) <= 8 or any(not isinstance(s,str) or not re.fullmatch(r"[A-Z]{1,2}\d{1,3}",s) for s in seats) or len(set(seats)) != len(seats):
        return JsonResponse({"error":"Invalid show, seats, or email"}, status=400)
    try:
        idempotency_key = uuid.UUID(request.headers.get("Idempotency-Key",""))
    except (ValueError,TypeError,AttributeError):
        return JsonResponse({"error":"A valid Idempotency-Key header is required."},status=400)
    if not _payment_is_configured():
        return JsonResponse({"error":"Online payments are not configured. Please try again later."},status=503)
    email = email.strip().lower()
    canonical_seats = sorted(seats)
    request_fingerprint = hashlib.sha256(
        json.dumps([show_id,email,canonical_seats],separators=(",",":")).encode("utf-8")
    ).hexdigest()
    existing = Booking.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        return _payment_response_for_booking(existing,request_fingerprint)
    now = timezone.now()
    try:
        with transaction.atomic():
            show = Show.objects.get(pk=show_id, starts_at__gt=now)
            expired = SeatHold.objects.filter(show=show,expires_at__lte=now,booking__status=Booking.Status.PENDING)
            expired_ids = list(expired.values_list("booking_id",flat=True).distinct())
            Booking.objects.filter(pk__in=expired_ids,status=Booking.Status.PENDING).update(status=Booking.Status.EXPIRED)
            SeatHold.objects.filter(show=show,expires_at__lte=now).exclude(booking__status=Booking.Status.CONFIRMED).delete()
            seat_indexes = map(_seat_number_index,seats)
            if any(index is None or index > show.seat_count for index in seat_indexes):
                return JsonResponse({"error":"Seat number out of range"},status=400)
            amount = len(seats)*show.seat_price_cents
            booking = Booking.objects.create(show=show,user_id=email,email=email,status=Booking.Status.PENDING,amount_cents=amount,seats_count=len(seats),idempotency_key=idempotency_key,request_fingerprint=request_fingerprint)
            SeatHold.objects.bulk_create([SeatHold(show=show,seat_number=seat,user_id=email,expires_at=now+timedelta(minutes=2),booking=booking) for seat in seats])
    except Show.DoesNotExist: return JsonResponse({"error":"Show unavailable"},status=404)
    except IntegrityError:
        existing = Booking.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return _payment_response_for_booking(existing,request_fingerprint)
        return JsonResponse({"error":"One or more seats were just taken. Choose again."},status=409)
    notify_seats(show.id)
    try:
        return _payment_response_for_booking(booking,request_fingerprint)
    except Exception:
        logger.exception("payment_intent_persistence_failed booking=%s",booking.id)
        return JsonResponse({"error":"Payment status could not be confirmed. Retry this booking safely."},status=502)

@require_POST
@csrf_exempt
@ratelimit(key="ip",rate="12/5m",method="POST",block=True)
def cancel_booking(request, booking_id):
    body = json_body(request)
    email = body.get("email","") if isinstance(body,dict) else ""
    if not isinstance(email,str):
        return JsonResponse({"error":"Invalid request"},status=400)
    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(pk=booking_id).first()
        if not booking or booking.email.lower() != email.strip().lower():
            return JsonResponse({"error":"Booking not found"},status=404)
        if booking.status == Booking.Status.CONFIRMED:
            return JsonResponse({"error":"Confirmed tickets cannot be cancelled here."},status=409)
        if booking.status not in {Booking.Status.PENDING,Booking.Status.CANCELLED}:
            return JsonResponse({"error":"This reservation can no longer be cancelled."},status=409)
        if booking.status == Booking.Status.PENDING:
            booking.status = Booking.Status.CANCELLED
            booking.save(update_fields=["status"])
            booking.seat_holds.all().delete()
            transaction.on_commit(lambda sid=str(booking.show_id): notify_seats(sid))
        payment_intent_id = booking.payment_intent_id
    if payment_intent_id:
        try:
            stripe.PaymentIntent.cancel(payment_intent_id,idempotency_key=f"cancel:{booking.id}")
        except stripe.error.InvalidRequestError:
            try:
                intent = stripe.PaymentIntent.retrieve(payment_intent_id)
            except stripe.error.StripeError:
                logger.exception("payment_intent_retrieve_after_cancel_failed booking=%s",booking.id)
                return JsonResponse({"error":"Reservation was cancelled, but payment status could not be verified."},status=502)
            if intent.status == "succeeded":
                refund_late_payment.delay(payment_intent_id)
            elif intent.status != "canceled":
                logger.warning("payment_cancel_not_confirmed booking=%s status=%s",booking.id,intent.status)
                return JsonResponse({"error":"Reservation was cancelled, but payment cancellation is still pending."},status=502)
        except stripe.error.StripeError as exc:
            logger.warning("payment_intent_cancel_failed booking=%s reason=%s",booking.id,type(exc).__name__)
            return JsonResponse({"error":"Reservation was cancelled, but payment cancellation is still pending."},status=502)
    return JsonResponse({"bookingId":str(booking.id),"status":booking.status})

@require_GET
def booking_status(request, booking_id):
    booking = Booking.objects.select_related("show__movie","show__theater").filter(pk=booking_id).first()
    if not booking: return JsonResponse({"error":"Booking not found"},status=404)
    return JsonResponse({"id":str(booking.id),"status":booking.status,"amount_cents":booking.amount_cents,"payment_id":booking.payment_id,"created_at":booking.created_at.isoformat(),"starts_at":booking.show.starts_at.isoformat(),"title":booking.show.movie.title,"theater":booking.show.theater.name,"seats":list(booking.seat_holds.order_by("seat_number").values_list("seat_number",flat=True))})

def notify_seats(show_id):
    try:
        taken=list(SeatHold.objects.filter(show_id=show_id).filter(Q(expires_at__gt=timezone.now())|Q(booking__status=Booking.Status.CONFIRMED)).values_list("seat_number",flat=True))
        async_to_sync(get_channel_layer().group_send)(f"show_{str(show_id).replace('-', '')}",{"type":"seat.update","taken":taken})
    except Exception: logger.exception("seat_broadcast_failed show=%s",show_id)

@csrf_exempt
@require_POST
def stripe_webhook(request):
    signature = request.headers.get("Stripe-Signature", "")
    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponse("Webhook verification is not configured",status=503)
    try: event = stripe.Webhook.construct_event(request.body,signature,settings.STRIPE_WEBHOOK_SECRET)
    except (ValueError, stripe.error.SignatureVerificationError): return HttpResponse("Invalid webhook signature",status=400)
    try:
        with transaction.atomic():
            _, created = WebhookEvent.objects.get_or_create(event_id=event["id"])
            if not created:
                if event["type"] == "payment_intent.succeeded":
                    intent = event["data"]["object"]
                    booking = Booking.objects.filter(payment_intent_id=intent["id"]).first()
                    if not booking or booking.status != Booking.Status.CONFIRMED:
                        transaction.on_commit(lambda pid=intent["id"]: refund_late_payment.delay(pid))
                return HttpResponse(status=200)
            if event["type"] in {"payment_intent.succeeded","payment_intent.canceled"}:
                intent = event["data"]["object"]
                booking = Booking.objects.select_for_update().filter(payment_intent_id=intent["id"]).first()
                if event["type"] == "payment_intent.canceled":
                    if booking and booking.status == Booking.Status.PENDING:
                        booking.status = Booking.Status.CANCELLED
                        booking.save(update_fields=["status"])
                        booking.seat_holds.all().delete()
                        transaction.on_commit(lambda sid=str(booking.show_id): notify_seats(sid))
                else:
                    should_refund = not booking
                    if booking:
                        booking.payment_id = str(intent.get("latest_charge") or intent["id"])
                        metadata = intent.get("metadata") or {}
                        valid_payment = (
                            metadata.get("bookingId") == str(booking.id)
                            and int(intent.get("amount_received") or 0) == booking.amount_cents
                            and str(intent.get("currency","")).lower() == "inr"
                        )
                        if booking.status == Booking.Status.PENDING and valid_payment:
                            valid_holds = booking.seat_holds.filter(expires_at__gt=timezone.now()).count() == booking.seats_count
                            if valid_holds:
                                booking.status = Booking.Status.CONFIRMED
                                booking.save(update_fields=["status","payment_id"])
                                transaction.on_commit(lambda bid=str(booking.id): send_booking_confirmation.delay(bid))
                                transaction.on_commit(lambda sid=str(booking.show_id): notify_seats(sid))
                            else:
                                booking.status = Booking.Status.EXPIRED
                                booking.save(update_fields=["status","payment_id"])
                                booking.seat_holds.all().delete()
                                should_refund = True
                        elif booking.status != Booking.Status.CONFIRMED:
                            if booking.status == Booking.Status.PENDING:
                                booking.status = Booking.Status.FAILED if not valid_payment else Booking.Status.EXPIRED
                                booking.save(update_fields=["status","payment_id"])
                                booking.seat_holds.all().delete()
                                transaction.on_commit(lambda sid=str(booking.show_id): notify_seats(sid))
                            else:
                                booking.save(update_fields=["payment_id"])
                            should_refund = True
                    if should_refund:
                        transaction.on_commit(lambda pid=intent["id"]: refund_late_payment.delay(pid))
            elif event["type"] == "payment_intent.payment_failed":
                logger.info("payment_attempt_failed stripe_event=%s",event["id"])
    except Exception:
        logger.exception("stripe_webhook_processing_failed stripe_event=%s",event["id"])
        return HttpResponse(status=500)
    cache.delete("admin:analytics")
    return HttpResponse(status=200)

@require_POST
@csrf_exempt
@ratelimit(key="ip",rate="8/15m",method="POST",block=True)
def admin_login(request):
    body=json_body(request)
    if not isinstance(body,dict): return JsonResponse({"error":"Invalid credentials"},status=401)
    user=authenticate(request,username=body.get("email",""),password=body.get("password",""))
    if not user or not user.is_active or not user.is_staff: return JsonResponse({"error":"Invalid credentials"},status=401)
    token=jwt.encode({"sub":str(user.pk),"role":"admin","exp":timezone.now()+timedelta(hours=2),"iss":"reel"},settings.SECRET_KEY,algorithm="HS256")
    return JsonResponse({"token":token,"expiresIn":7200})

def admin_user(request):
    token=request.headers.get("Authorization","").removeprefix("Bearer ")
    try:
        data=jwt.decode(token,settings.SECRET_KEY,algorithms=["HS256"],issuer="reel")
        if data.get("role")!="admin": return None
        return User.objects.filter(pk=data["sub"],is_active=True,is_staff=True).first()
    except (jwt.PyJWTError, KeyError, TypeError): return None

@require_GET
def admin_analytics(request):
    if not admin_user(request): return JsonResponse({"error":"Admin authentication required"},status=401)
    cached=cache.get("admin:analytics")
    if cached: return JsonResponse(cached)
    now=timezone.now()
    confirmed=Booking.objects.filter(status=Booking.Status.CONFIRMED,created_at__gte=now-timedelta(days=30))
    totals=confirmed.aggregate(monthly=Sum("amount_cents"),daily=Sum("amount_cents",filter=Q(created_at__gte=now-timedelta(days=1))),weekly=Sum("amount_cents",filter=Q(created_at__gte=now-timedelta(days=7))))
    revenue=list(confirmed.annotate(day=TruncDate("created_at")).values("day").annotate(cents=Sum("amount_cents")).order_by("day"))
    popular=list(confirmed.values("show__movie__title").annotate(bookings=Count("id")).order_by("-bookings")[:10])
    with connection.cursor() as cursor:
        cursor.execute("""WITH per_show AS (
            SELECT s.id,s.theater_id,s.seat_count,count(h.id) FILTER(WHERE b.status='confirmed') AS sold
            FROM movies_show s LEFT JOIN movies_seathold h ON h.show_id=s.id
            LEFT JOIN movies_booking b ON b.id=h.booking_id
            WHERE s.starts_at >= %s AND s.starts_at < %s GROUP BY s.id
        ) SELECT t.name,round(100.0*sum(p.sold)/NULLIF(sum(p.seat_count),0),1) AS occupancy_pct
          FROM per_show p JOIN movies_theater t ON t.id=p.theater_id
          GROUP BY t.id,t.name ORDER BY occupancy_pct DESC LIMIT 10""",[now-timedelta(days=30),now])
        theaters=[{"name":row[0],"occupancy_pct":row[1]} for row in cursor.fetchall()]
    hours=list(Booking.objects.filter(created_at__gte=now-timedelta(days=30)).annotate(hour=ExtractHour("created_at",tzinfo=timezone.get_default_timezone())).values("hour").annotate(bookings=Count("id")).order_by("-bookings")[:8])
    resolved=Booking.objects.filter(created_at__gte=now-timedelta(days=30),status__in=[Booking.Status.CONFIRMED,Booking.Status.CANCELLED,Booking.Status.FAILED]).aggregate(cancelled=Count("id",filter=Q(status=Booking.Status.CANCELLED)),total=Count("id"))
    result={"revenue":[{"day":r["day"].isoformat(),"cents":r["cents"] or 0} for r in revenue],"revenueTotals":{k:v or 0 for k,v in totals.items()},"popular":[{"title":r["show__movie__title"],"bookings":r["bookings"]} for r in popular],"theaters":[{"name":r["name"],"occupancy_pct":float(r["occupancy_pct"] or 0)} for r in theaters],"peakHours":[{"hour":r["hour"],"bookings":r["bookings"]} for r in hours],"cancellationRate":round(100*resolved["cancelled"]/resolved["total"],1) if resolved["total"] else 0,"failedEmails":MailFailure.objects.filter(failed_at__gte=now-timedelta(days=30)).count()}
    cache.set("admin:analytics",result,60)
    return JsonResponse(result)
