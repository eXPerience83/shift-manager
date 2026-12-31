"""Clear expired session and password rate-limit state."""

from django.contrib.sessions.backends.db import SessionStore
from django.core.management.base import BaseCommand
from django.utils import timezone

from shift_manager.accounts.models import LoginWindow, ReportProof, TrustedDevice
from shift_manager.accounts.sessions import session_time


class Command(BaseCommand):
    help = "Purge expired sessions and devices, and password limits older than 24 hours."

    def handle(self, *args, **options):
        SessionStore.clear_expired()
        count, _ = LoginWindow.objects.filter(minute__lt=session_time() // 60 - 1440).delete()
        devices, _ = TrustedDevice.objects.filter(expires_at__lte=timezone.now()).delete()
        ReportProof.objects.filter(expires_at__lte=timezone.now()).delete()
        self.stdout.write(
            f"Cleared expired sessions, {devices} expired devices and {count} stale sign-in counters."
        )
