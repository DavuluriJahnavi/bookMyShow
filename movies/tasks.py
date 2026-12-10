import logging
from celery import shared_task, Task
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.db import transaction
from django.utils import timezone
from django.db.models import Q
from .models import Booking, MailFailure, SeatHold

logger = logging.getLogger("reel")

class ConfirmMailTask(Task):
    autoretry_for = (Exception,)
    retry_backoff = True
    retry_backoff_max = 300
    retry_jitter = True
    max_retries = 4

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        booking_id = args[0] if args else None
        booking = Booking.objects.filter(pk=booking_id).first()
        if booking:
            MailFailure.objects.create(booking=booking,recipient=booking.email,error=str(exc)[:1000])
        logger.error("booking_email_failed booking=%s task=%s error=%s",booking_id,task_id,type(exc).__name__)

@shared_task(bind=True,base=ConfirmMailTask,name="movies.send_booking_confirmation")
def send_booking_confirmation(self, booking_id):
    booking=Booking.objects.select_related("show__movie","show__theater").prefetch_related("seat_holds").get(pk=booking_id,status=Booking.Status.CONFIRMED)
    context={"name":booking.email.split("@")[0],"movie":booking.show.movie.title,"show_time":timezone.localtime(booking.show.starts_at).strftime("%A, %d %B %Y · %I:%M %p"),"theater":booking.show.theater.name,"seats":", ".join(booking.seat_holds.order_by("seat_number").values_list("seat_number",flat=True)),"payment_id":booking.payment_id,"booking_id":booking.id}
    html=render_to_string("emails/booking_confirmation.html",context)
    plain=render_to_string("emails/booking_confirmation.txt",context)
    mail=EmailMultiAlternatives(subject=f"Tickets confirmed · {booking.show.movie.title}",body=plain,from_email=settings.DEFAULT_FROM_EMAIL,to=[booking.email])
    mail.attach_alternative(html,"text/html")
    mail.send(fail_silently=False)

@shared_task(name="movies.refund_late_payment",autoretry_for=(Exception,),retry_backoff=True,max_retries=5)
def refund_late_payment(payment_intent_id,event_id=None):
    import stripe
    stripe.api_key=settings.STRIPE_SECRET_KEY
    stripe.Refund.create(payment_intent=payment_intent_id,idempotency_key=f"late-refund:{payment_intent_id}")

@shared_task(name="movies.expire_seat_holds")
def expire_seat_holds():
    now=timezone.now()
    show_ids=list(SeatHold.objects.filter(expires_at__lte=now,booking__status=Booking.Status.PENDING).values_list("show_id",flat=True).distinct())
    with transaction.atomic():
        expired=list(SeatHold.objects.filter(expires_at__lte=now,booking__status=Booking.Status.PENDING).values_list("booking_id",flat=True).distinct())
        Booking.objects.filter(pk__in=expired,status=Booking.Status.PENDING).update(status=Booking.Status.EXPIRED)
        SeatHold.objects.filter(expires_at__lte=now).exclude(booking__status=Booking.Status.CONFIRMED).delete()
    layer=get_channel_layer()
    for show_id in show_ids:
        taken=list(SeatHold.objects.filter(show_id=show_id).filter(Q(expires_at__gt=now)|Q(booking__status=Booking.Status.CONFIRMED)).values_list("seat_number",flat=True))
        async_to_sync(layer.group_send)(f"show_{str(show_id).replace('-', '')}",{"type":"seat.update","taken":taken})
