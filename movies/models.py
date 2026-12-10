import uuid
from django.conf import settings
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.db import models
from django.db.models.functions import Lower

class Genre(models.Model):
    name = models.CharField(max_length=40, unique=True)
    class Meta: ordering = ["name"]
    def __str__(self): return self.name

class Language(models.Model):
    name = models.CharField(max_length=40, unique=True)
    class Meta: ordering = ["name"]
    def __str__(self): return self.name

class Movie(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=180)
    synopsis = models.TextField(blank=True)
    poster_url = models.URLField(max_length=500, blank=True)
    trailer_url = models.URLField(max_length=500, blank=True, null=True)
    rating = models.DecimalField(max_digits=3, decimal_places=1, default=0)
    release_date = models.DateField(blank=True, null=True)
    duration_minutes = models.PositiveSmallIntegerField(default=120)
    genres = models.ManyToManyField(Genre, related_name="movies")
    languages = models.ManyToManyField(Language, related_name="movies")
    featured = models.BooleanField(default=False)
    class Meta:
        ordering = ["-release_date", "id"]
        indexes = [
            GinIndex(OpClass(Lower("title"), name="gin_trgm_ops"), name="movie_title_trgm"),
            GinIndex(OpClass(Lower("synopsis"), name="gin_trgm_ops"), name="movie_synopsis_trgm"),
            models.Index(OpClass(Lower("title"), name="varchar_pattern_ops"), name="movie_title_prefix_idx"),
            models.Index(fields=["-release_date", "id"], name="movie_release_id_idx"),
            models.Index(fields=["-rating", "id"], name="movie_rating_id_idx"),
            models.Index(fields=["title", "id"], name="movie_title_id_idx"),
        ]
    def __str__(self): return self.title

class Theater(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=180)
    address = models.CharField(max_length=300)
    def __str__(self): return self.name

class Show(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name="shows")
    theater = models.ForeignKey(Theater, on_delete=models.PROTECT, related_name="shows")
    starts_at = models.DateTimeField(db_index=True)
    seat_count = models.PositiveSmallIntegerField(default=80)
    seat_price_cents = models.PositiveIntegerField(default=24000)
    class Meta:
        indexes = [models.Index(fields=["movie", "starts_at"], name="show_movie_time_idx")]

class Booking(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    show = models.ForeignKey(Show, on_delete=models.PROTECT, related_name="bookings")
    user_id = models.CharField(max_length=200)
    email = models.EmailField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment_intent_id = models.CharField(max_length=100, unique=True, blank=True, null=True)
    payment_id = models.CharField(max_length=100, blank=True)
    idempotency_key = models.UUIDField(unique=True, blank=True, null=True)
    request_fingerprint = models.CharField(max_length=64, blank=True)
    amount_cents = models.PositiveIntegerField()
    seats_count = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    class Meta:
        indexes = [models.Index(fields=["status", "created_at"], name="booking_status_created_idx"), models.Index(fields=["show", "status"], name="booking_show_status_idx")]

class SeatHold(models.Model):
    show = models.ForeignKey(Show, on_delete=models.CASCADE, related_name="seat_holds")
    seat_number = models.CharField(max_length=5)
    user_id = models.CharField(max_length=200)
    expires_at = models.DateTimeField(db_index=True)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, blank=True, null=True, related_name="seat_holds")
    class Meta:
        constraints = [models.UniqueConstraint(fields=["show", "seat_number"], name="unique_show_seat")]
        indexes = [models.Index(fields=["show", "expires_at"], name="hold_show_expiry_idx")]

class WebhookEvent(models.Model):
    event_id = models.CharField(max_length=255, primary_key=True)
    received_at = models.DateTimeField(auto_now_add=True)

class MailFailure(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.SET_NULL, null=True, blank=True)
    recipient = models.EmailField()
    error = models.CharField(max_length=1000)
    failed_at = models.DateTimeField(auto_now_add=True, db_index=True)
