import os
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

class Command(BaseCommand):
    help = "Create the initial Django admin from environment variables; never prints the password."
    def handle(self, *args, **options):
        email=os.getenv("ADMIN_EMAIL","").strip().lower()
        password=os.getenv("ADMIN_PASSWORD","")
        if not email or not password or len(password)<14: raise CommandError("Set ADMIN_EMAIL and an ADMIN_PASSWORD of at least 14 characters.")
        User=get_user_model()
        if User.objects.filter(username=email).exists():
            self.stdout.write("Admin already exists; stored credentials were left unchanged.")
            return
        User.objects.create_superuser(username=email,email=email,password=password)
        self.stdout.write(self.style.SUCCESS(f"Admin account created for {email}. Password was not displayed."))
