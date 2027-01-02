"""Provision or replace a factor through a private operator terminal."""

import sys
from getpass import getpass

import pyotp
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError
from django.views.decorators.debug import sensitive_variables

from shift_manager.accounts.factors import enroll, enroll_report_factor
from shift_manager.accounts.models import User


class Command(BaseCommand):
    help = "Enroll or reset a staff factor from an approved private terminal."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--reports-only", action="store_true")

    @sensitive_variables()
    def handle(self, *args, **options):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError("Use an interactive, private terminal.")
        try:
            user = User.objects.get(username=options["username"], is_active=True)
        except User.DoesNotExist as error:
            raise CommandError("Active account not found.") from error
        if options["reports_only"]:
            if input("Enroll a new report-only factor for this verified account? [y/N] ") != "y":
                return
            seed = pyotp.random_base32()
            self.stdout.write(
                f"Authenticator setup key (TOTP, SHA-1, 6 digits, 30 seconds): {seed}"
            )
            password = getpass("Confirm the account password: ")
            code = getpass("Confirm with the new authenticator code: ")
            try:
                _, recovery = enroll_report_factor(user, password=password, seed=seed, code=code)
            except PermissionDenied:
                raise CommandError(
                    "Report-only enrollment was denied. Discard the unused setup key."
                ) from None
        else:
            if input("Replace this account's factor and invalidate its sessions? [y/N] ") != "y":
                return
            seed, recovery = enroll(user)
            self.stdout.write(
                f"Authenticator setup key (TOTP, SHA-1, 6 digits, 30 seconds): {seed}"
            )
        self.stdout.write("One-time recovery codes:\n" + "\n".join(recovery))
