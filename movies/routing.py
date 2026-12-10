from django.urls import re_path
from .consumers import ShowSeatsConsumer

websocket_urlpatterns = [re_path(r"ws/shows/(?P<show_id>[0-9a-f-]{36})/seats$", ShowSeatsConsumer.as_asgi())]
