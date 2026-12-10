from django.contrib import admin
from .models import Booking, Genre, Language, MailFailure, Movie, SeatHold, Show, Theater, WebhookEvent

@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = ("title", "rating", "release_date", "featured")
    list_filter = ("featured", "genres", "languages")
    search_fields = ("title", "synopsis")
    filter_horizontal = ("genres", "languages")

admin.site.register([Booking, Genre, Language, MailFailure, SeatHold, Show, Theater, WebhookEvent])
