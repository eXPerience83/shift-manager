"""Create isolated synthetic locations for the authorized private rehearsal."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.utils import timezone

from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    Organization,
    User,
    validate_timezone,
)
from shift_manager.queue.models import (
    BUILT_IN_CATEGORY_NAMES,
    Interaction,
    QueueEntry,
    ServiceCategory,
    VisitDetails,
)


class Command(BaseCommand):
    help = (
        "Create fictional pilot stores, queue activity, and scoped grants "
        "in the dedicated database."
    )

    def add_arguments(self, parser):
        parser.add_argument("--agent", required=True, help="Existing synthetic staff username.")
        parser.add_argument("--coordinator", help="Existing synthetic coordinator username.")
        parser.add_argument(
            "--location-admin", help="Existing synthetic first-store admin username."
        )
        parser.add_argument("--locations", type=int, default=2, choices=range(1, 35))
        parser.add_argument(
            "--timezone", default="UTC", help="IANA time zone for operating stores."
        )
        parser.add_argument(
            "--demo-content",
            action="store_true",
            help="Add fictional history and queue activity for a walkthrough.",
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
                options["agent"],
                options["coordinator"],
                options["location_admin"],
                options["locations"],
                options["timezone"],
                options["demo_content"],
            )
        except ValidationError as error:
            raise CommandError(error.messages[0]) from error
        except IntegrityError as error:
            raise CommandError(
                "Pilot seeding was rolled back after a database conflict."
            ) from error
        content = "sample activity and " if options["demo_content"] else ""
        self.stdout.write(
            f"Created {options['locations']} fictional locations, {content}explicit grants."
        )

    @transaction.atomic
    def _seed(self, agent_name, coordinator_name, admin_name, count, timezone_name, demo_content):
        if not 1 <= count <= 34:
            raise CommandError("Choose between 1 and 34 locations.")
        if Organization.objects.exists():
            raise CommandError("The pilot command requires an empty organization inventory.")
        names = [name for name in (agent_name, coordinator_name, admin_name) if name is not None]
        if len(set(names)) != len(names):
            raise CommandError("Use a distinct synthetic identity for each test role.")
        if demo_content and (coordinator_name is None or admin_name is None):
            raise CommandError(
                "Demo content requires distinct synthetic agent, coordinator, and admin accounts."
            )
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

        # Optional commercial MFA applies only to the explicitly selected synthetic demo profile.
        organization = Organization.objects.create(
            name="Fictional Stores A", agent_mfa_required=not demo_content
        )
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
        grants = [
            LocationGrant(user=accounts[agent_name], location=location, role=role.AGENT)
            for location in locations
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
        if demo_content:
            categories = list(
                ServiceCategory.objects.filter(organization=organization).order_by("pk")
            )
            categories.extend(
                ServiceCategory.objects.bulk_create(
                    [
                        ServiceCategory(organization=organization, name="Product advice"),
                        ServiceCategory(organization=organization, name="Returns"),
                    ]
                )
            )
            self._seed_activity(locations, accounts[agent_name], categories)

    @staticmethod
    def _seed_activity(locations, agent, categories):
        """Populate only fictional queue and follow-up records for a short demonstration."""
        now = timezone.now()
        today = timezone.localdate(now, ZoneInfo(locations[0].timezone_name))
        store = locations[0]
        for number, days_ago in enumerate((28, 20, 13, 7, 2, 0), start=1):
            arrived = now - timedelta(days=days_ago, hours=2)
            entry = QueueEntry.objects.create(
                location=store,
                number=number,
                service_category=categories[number % len(categories)],
                category_label=categories[number % len(categories)].name,
                created_by=agent,
                arrived_at=arrived,
            )
            Interaction.objects.create(
                entry=entry,
                agent=agent,
                started_at=arrived + timedelta(minutes=8),
                ended_at=arrived + timedelta(minutes=25),
            )
            if number <= 4:
                offsets = (-3, 0, 3, None)
                offset = offsets[number - 1]
                VisitDetails.objects.create(
                    entry=entry,
                    customer_type=VisitDetails.CustomerType.RESIDENTIAL,
                    customer_name=f"Demo Visitor {number:02}",
                    phone=f"+120255501{number:02}",
                    email=f"visitor{number:02}@example.invalid",
                    notes="Review the fictional request and confirm the next step.",
                    follow_up=True,
                    next_contact=today + timedelta(days=offset) if offset is not None else None,
                )

        # A current service interaction and two waiting turns make the queue useful at a glance.
        active_store = locations[1] if len(locations) > 1 else store
        active_number = 1 if active_store != store else 7
        active = QueueEntry.objects.create(
            location=active_store,
            number=active_number,
            service_category=categories[0],
            category_label=categories[0].name,
            created_by=agent,
            arrived_at=now - timedelta(minutes=12),
        )
        Interaction.objects.create(entry=active, agent=agent, started_at=now - timedelta(minutes=5))
        first_waiting = 7 if active_store != store else 8
        for number in range(first_waiting, first_waiting + 2):
            QueueEntry.objects.create(
                location=store,
                number=number,
                service_category=categories[number % len(categories)],
                category_label=categories[number % len(categories)].name,
                created_by=agent,
                arrived_at=now - timedelta(minutes=10 - number),
            )
