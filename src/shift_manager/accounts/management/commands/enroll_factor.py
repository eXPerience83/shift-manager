"""Provision or replace a factor through a private operator terminal."""

import sys

from django.core.management.base import BaseCommand, CommandError
from django.views.decorators.debug import sensitive_variables

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import User


class Command(BaseCommand):
    help = "Enroll or reset a staff factor from an approved private terminal."

    def add_arguments(self, parser):
        parser.add_argument("username")

    @sensitive_variables()
    def handle(self, *args, **options):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError("Use an interactive, private terminal.")
        try:
            user = User.objects.get(username=options["username"], is_active=True)
        except User.DoesNotExist as error:
            raise CommandError("Active account not found.") from error
        if input("Replace this account's factor and invalidate its sessions? [y/N] ") != "y":
            return
        seed, recovery = enroll(user)
        self.stdout.write(f"Authenticator setup key (TOTP, SHA-1, 6 digits, 30 seconds): {seed}")
        self.stdout.write("One-time recovery codes:\n" + "\n".join(recovery))
