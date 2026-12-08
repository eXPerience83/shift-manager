"""Keep pilot seeding explicitly scoped to fictional data."""

from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.permissions import locations_for
from shift_manager.queue.models import Interaction, QueueEntry, ServiceCategory, VisitDetails


@pytest.mark.django_db
def test_seed_requires_confirmation_and_preserves_a_negative_control():
    staff = User.objects.create_user(username="synthetic-operator")
    coordinator = User.objects.create_user(username="synthetic-coordinator")
    admin = User.objects.create_user(username="synthetic-admin")
    with pytest.raises(CommandError, match="confirm synthetic seeding"):
        call_command("seed_pilot", agent=staff.username, locations=2, stdout=StringIO())
    assert not Organization.objects.exists()
    # Substitute only the command's guard, leaving the connection on pytest's database.
    pilot_settings = SimpleNamespace(DATABASES={"default": {"NAME": "shift_test"}})
    with patch("shift_manager.queue.management.commands.seed_pilot.settings", pilot_settings):
        with pytest.raises(CommandError, match="requires distinct synthetic agent"):
            call_command(
                "seed_pilot",
                agent=staff.username,
                demo_content=True,
                confirm_synthetic=True,
                stdout=StringIO(),
            )
        assert not Organization.objects.exists()
        with pytest.raises(CommandError, match="valid IANA time zone"):
            call_command(
                "seed_pilot",
                agent=staff.username,
                confirm_synthetic=True,
                timezone="Not/A_Zone",
                stdout=StringIO(),
            )
        assert not Organization.objects.exists()
        call_command(
            "seed_pilot",
            agent=staff.username,
            coordinator=coordinator.username,
            location_admin=admin.username,
            locations=2,
            timezone="Europe/Madrid",
            confirm_synthetic=True,
            demo_content=True,
            stdout=StringIO(),
        )
        with pytest.raises(CommandError, match="empty organization inventory"):
            call_command(
                "seed_pilot",
                agent=staff.username,
                locations=2,
                confirm_synthetic=True,
                stdout=StringIO(),
            )
    assert Location.objects.count() == 3
    assert QueueEntry.objects.count() == 9
    assert Interaction.objects.count() == 7
    assert Interaction.objects.filter(ended_at__isnull=True).count() == 1
    assert VisitDetails.objects.filter(follow_up=True).count() == 4
    assert VisitDetails.objects.filter(next_contact__isnull=True, follow_up=True).count() == 1
    assert list(
        VisitDetails.objects.filter(follow_up=True)
        .order_by("entry__number")
        .values_list("email", flat=True)
    ) == [
        "visitor01@example.invalid",
        "visitor02@example.invalid",
        "visitor03@example.invalid",
        "visitor04@example.invalid",
    ]
    assert (
        ServiceCategory.objects.filter(
            organization__name="Fictional Stores A", legacy_code=""
        ).count()
        == 2
    )
    assert not Organization.objects.get(name="Fictional Stores A").agent_mfa_required
    assert list(
        locations_for(staff, roles=[LocationGrant.Role.AGENT])
        .order_by("name")
        .values_list("name", "timezone_name")
    ) == [
        ("Synthetic Store 01", "Europe/Madrid"),
        ("Synthetic Store 02", "Europe/Madrid"),
    ]
    assert locations_for(coordinator, roles=[LocationGrant.Role.COORDINATOR]).count() == 2
    assert (
        locations_for(admin, roles=[LocationGrant.Role.LOCATION_ADMIN]).get().name
        == "Synthetic Store 01"
    )


@pytest.mark.django_db
def test_seed_keeps_smoke_profile_empty_and_commercial_mfa_required():
    staff = User.objects.create_user(username="synthetic-smoke-agent")
    pilot_settings = SimpleNamespace(DATABASES={"default": {"NAME": "shift_test"}})
    with patch("shift_manager.queue.management.commands.seed_pilot.settings", pilot_settings):
        call_command(
            "seed_pilot",
            agent=staff.username,
            locations=1,
            confirm_synthetic=True,
            stdout=StringIO(),
        )

    assert not QueueEntry.objects.exists()
    assert Organization.objects.get(name="Fictional Stores A").agent_mfa_required
