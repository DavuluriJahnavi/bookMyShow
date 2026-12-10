from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.db.models import Q
from channels.db import database_sync_to_async
from .models import SeatHold, Booking

class ShowSeatsConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.show_id = self.scope["url_route"]["kwargs"]["show_id"]
        self.group_name = f"show_{self.show_id.replace('-', '')}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        await self.send_json({"type":"seats.snapshot","taken":await self.taken_seats()})

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        # The socket is broadcast-only. Seat changes are authorized and committed by the HTTP API.
        await self.send_json({"type":"error","message":"Use the booking API to reserve seats."})

    async def seat_update(self, event):
        await self.send_json({"type":"seats.update","taken":event["taken"]})

    @database_sync_to_async
    def taken_seats(self):
        from django.utils import timezone
        return list(SeatHold.objects.filter(show_id=self.show_id).filter(Q(expires_at__gt=timezone.now())|Q(booking__status=Booking.Status.CONFIRMED)).values_list("seat_number",flat=True))
