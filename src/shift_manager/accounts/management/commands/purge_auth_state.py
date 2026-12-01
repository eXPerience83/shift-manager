"""Clear expired session and password rate-limit state."""

from django.contrib.sessions.backends.db import SessionStore
from django.core.management.base import BaseCommand

from shift_manager.accounts.models import LoginWindow
from shift_manager.accounts.sessions import session_time


class Command(BaseCommand):
    help = "Purge expired sessions and password limits older than 24 hours."

    def handle(self, *args, **options):
        SessionStore.clear_expired()
        count, _ = LoginWindow.objects.filter(minute__lt=session_time() // 60 - 1440).delete()
        self.stdout.write(f"Cleared expired sessions and {count} stale sign-in counters.")
