from django.contrib import admin
from django.urls import path, include, re_path
from movies.views import frontend, stripe_webhook

urlpatterns = [path("django-admin/", admin.site.urls), path("webhooks/stripe", stripe_webhook), path("api/", include("movies.urls")), path("", frontend)]
urlpatterns += [re_path(r"^(?!api/|ws/|webhooks/|django-admin/).*$", frontend)]
