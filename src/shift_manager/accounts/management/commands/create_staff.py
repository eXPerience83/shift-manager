"""Create an active staff identity without granting administrative rights."""

import sys
from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError
from django.views.decorators.debug import sensitive_variables

from shift_manager.accounts.models import User


class Command(BaseCommand):
    help = "Create a staff identity from a private terminal, without granting operational roles."

    def add_arguments(self, parser):
        parser.add_argument("username")

    @sensitive_variables()
    def handle(self, *args, **options):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError("Use an interactive, private terminal.")
        user = User(username=User.normalize_username(options["username"]))
        credential = getpass("Password: ")
        if credential != getpass("Confirm password: "):
            raise CommandError("Passwords differ.")
        try:
            validate_password(credential, user=user)
            user.set_password(credential)
            user.full_clean()
            user.save(force_insert=True)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error
        except IntegrityError as error:
            raise CommandError("The username already exists.") from error
        self.stdout.write("Account created. Enroll a second factor before sign-in.")
