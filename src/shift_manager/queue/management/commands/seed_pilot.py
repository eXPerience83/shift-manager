"""Create isolated synthetic locations for the authorized private rehearsal."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from shift_manager.accounts.models import Location, LocationGrant, Organization, User


class Command(BaseCommand):
    help = "Create up to 34 fictional stores and scoped grants in the dedicated pilot database."

    def add_arguments(self, parser):
        parser.add_argument("--agent", required=True, help="Existing synthetic staff username.")
        parser.add_argument("--locations", type=int, default=2, choices=range(1, 35))
        parser.add_argument("--confirm-synthetic", action="store_true")

    def handle(self, *args, **options):
        if (
            not options["confirm_synthetic"]
            or settings.DATABASES["default"]["NAME"] != "shift_test"
        ):
            raise CommandError(
                "Use the dedicated shift_test database and confirm synthetic seeding."
            )
        try:
            self._seed(options["agent"], options["locations"])
        except IntegrityError as error:
            raise CommandError(
                "Pilot seeding was rolled back after a database conflict."
            ) from error
        self.stdout.write(
            f"Created {options['locations']} fictional locations and explicit grants."
        )

    @transaction.atomic
    def _seed(self, username, count):
        if Organization.objects.exists():
            raise CommandError("The pilot command requires an empty organization inventory.")
        agent = (
            User.objects.filter(
                username=username,
                username__startswith="synthetic-",
                is_active=True,
                is_staff=False,
                is_superuser=False,
            )
            .select_for_update()
            .first()
        )
        if agent is None:
            raise CommandError("Create an active, unprivileged synthetic staff identity first.")

        organization = Organization.objects.create(name="Fictional Stores A")
        locations = Location.objects.bulk_create(
            Location(organization=organization, name=f"Synthetic Store {number:02}")
            for number in range(1, count + 1)
        )
        LocationGrant.objects.bulk_create(
            LocationGrant(user=agent, location=location, role=LocationGrant.Role.AGENT)
            for location in locations
        )
        other = Organization.objects.create(name="Fictional Stores B")
        Location.objects.create(organization=other, name="Synthetic Control")
