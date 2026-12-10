from django.urls import path
from . import views

urlpatterns = [
    path("health", views.health),
    path("runtime-config.js", views.runtime_config),
    path("auth/status", views.customer_auth_status),
    path("auth/register", views.customer_register),
    path("auth/login", views.customer_login),
    path("auth/logout", views.customer_logout),
    path("movies", views.movie_list),
    path("movies/<uuid:movie_id>", views.movie_detail),
    path("trailers/<uuid:movie_id>", views.trailer),
    path("shows", views.show_list),
    path("bookings", views.create_booking),
    path("bookings/<uuid:booking_id>", views.booking_status),
    path("bookings/<uuid:booking_id>/cancel", views.cancel_booking),
    path("admin/login", views.admin_login),
    path("admin/analytics", views.admin_analytics),
]
