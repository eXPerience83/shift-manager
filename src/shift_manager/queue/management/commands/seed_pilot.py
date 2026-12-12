"""Create isolated synthetic locations for the authorized private rehearsal."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    Organization,
    User,
    validate_timezone,
)
from shift_manager.queue.models import BUILT_IN_CATEGORY_NAMES, ServiceCategory


class Command(BaseCommand):
    help = "Create up to 34 fictional stores and scoped grants in the dedicated pilot database."

    def add_arguments(self, parser):
        parser.add_argument("--agent", required=True, help="Existing synthetic staff username.")
        parser.add_argument(
            "--additional-agent",
            action="append",
            default=[],
            help="Repeat for each remaining location in the capacity fixture.",
        )
        parser.add_argument("--coordinator", help="Existing synthetic coordinator username.")
        parser.add_argument(
            "--location-admin", help="Existing synthetic first-store admin username."
        )
        parser.add_argument("--locations", type=int, default=2, choices=range(1, 35))
        parser.add_argument(
            "--timezone", default="UTC", help="IANA time zone for operating stores."
        )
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
            validate_timezone(options["timezone"])
            self._seed(
                [options["agent"], *options["additional_agent"]],
                options["coordinator"],
                options["location_admin"],
                options["locations"],
                options["timezone"],
            )
        except ValidationError as error:
            raise CommandError(error.messages[0]) from error
        except IntegrityError as error:
            raise CommandError(
                "Pilot seeding was rolled back after a database conflict."
            ) from error
        self.stdout.write(
            f"Created {options['locations']} fictional locations and explicit grants."
        )

    @transaction.atomic
    def _seed(self, agent_names, coordinator_name, admin_name, count, timezone_name):
        if not 1 <= count <= 34:
            raise CommandError("Choose between 1 and 34 locations.")
        if Organization.objects.exists():
            raise CommandError("The pilot command requires an empty organization inventory.")
        if len(agent_names) not in (1, count):
            raise CommandError("Supply one agent per store for the capacity fixture.")
        names = [name for name in (*agent_names, coordinator_name, admin_name) if name is not None]
        if len(set(names)) != len(names):
            raise CommandError("Use a distinct synthetic identity for each test account.")
        accounts = {
            user.username: user
            for user in User.objects.filter(
                username__in=names,
                username__startswith="synthetic-",
                is_active=True,
                is_staff=False,
                is_superuser=False,
            )
            .select_for_update()
            .order_by("pk")
        }
        if accounts.keys() != set(names):
            raise CommandError("Create active, unprivileged synthetic staff identities first.")

        organization = Organization.objects.create(name="Fictional Stores A")
        ServiceCategory.objects.bulk_create(
            ServiceCategory(organization=organization, legacy_code=code, name=name)
            for code, name in BUILT_IN_CATEGORY_NAMES.items()
        )
        locations = Location.objects.bulk_create(
            Location(
                organization=organization,
                name=f"Synthetic Store {number:02}",
                timezone_name=timezone_name,
            )
            for number in range(1, count + 1)
        )
        role = LocationGrant.Role
        if len(agent_names) == 1:
            agent_names = agent_names * count
        grants = [
            LocationGrant(user=accounts[name], location=location, role=role.AGENT)
            for name, location in zip(agent_names, locations, strict=True)
        ]
        if coordinator_name:
            grants.extend(
                LocationGrant(
                    user=accounts[coordinator_name], location=location, role=role.COORDINATOR
                )
                for location in locations
            )
        if admin_name:
            grants.append(
                LocationGrant(
                    user=accounts[admin_name], location=locations[0], role=role.LOCATION_ADMIN
                )
            )
        LocationGrant.objects.bulk_create(grants)
        other = Organization.objects.create(name="Fictional Stores B")
        Location.objects.create(organization=other, name="Synthetic Control")
