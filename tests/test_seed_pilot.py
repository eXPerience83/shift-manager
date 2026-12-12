"""Keep pilot seeding explicitly scoped to fictional data."""

from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.permissions import locations_for


@pytest.mark.django_db
def test_seed_requires_confirmation_and_preserves_a_negative_control():
    staff = User.objects.create_user(username="synthetic-operator")
    second = User.objects.create_user(username="synthetic-second-store")
    coordinator = User.objects.create_user(username="synthetic-coordinator")
    admin = User.objects.create_user(username="synthetic-admin")
    with pytest.raises(CommandError, match="confirm synthetic seeding"):
        call_command("seed_pilot", agent=staff.username, locations=2, stdout=StringIO())
    assert not Organization.objects.exists()
    # Substitute only the command's guard, leaving the connection on pytest's database.
    pilot_settings = SimpleNamespace(DATABASES={"default": {"NAME": "shift_test"}})
    with patch("shift_manager.queue.management.commands.seed_pilot.settings", pilot_settings):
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
            additional_agent=[second.username],
            coordinator=coordinator.username,
            location_admin=admin.username,
            locations=2,
            timezone="Europe/Madrid",
            confirm_synthetic=True,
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
    assert list(
        locations_for(staff, roles=[LocationGrant.Role.AGENT])
        .order_by("name")
        .values_list("name", "timezone_name")
    ) == [
        ("Synthetic Store 01", "Europe/Madrid"),
    ]
    assert (
        locations_for(second, roles=[LocationGrant.Role.AGENT]).get().name == "Synthetic Store 02"
    )
    assert locations_for(coordinator, roles=[LocationGrant.Role.COORDINATOR]).count() == 2
    assert (
        locations_for(admin, roles=[LocationGrant.Role.LOCATION_ADMIN]).get().name
        == "Synthetic Store 01"
    )


@pytest.mark.django_db
def test_capacity_seed_requires_and_assigns_distinct_store_agents():
    first = User.objects.create_user(username="synthetic-first")
    second = User.objects.create_user(username="synthetic-second")
    pilot_settings = SimpleNamespace(DATABASES={"default": {"NAME": "shift_test"}})
    with patch("shift_manager.queue.management.commands.seed_pilot.settings", pilot_settings):
        with pytest.raises(CommandError, match="one agent per store"):
            call_command("seed_pilot", agent=first.username, locations=2, confirm_synthetic=True)
        with pytest.raises(CommandError, match="distinct synthetic identity"):
            call_command(
                "seed_pilot",
                "--agent",
                first.username,
                "--additional-agent",
                first.username,
                "--locations",
                "2",
                "--confirm-synthetic",
            )
        with pytest.raises(CommandError, match="one agent per store"):
            call_command(
                "seed_pilot",
                "--agent",
                first.username,
                "--additional-agent",
                second.username,
                "--locations",
                "3",
                "--confirm-synthetic",
            )
        assert not Organization.objects.exists()
        call_command(
            "seed_pilot",
            "--agent",
            first.username,
            "--additional-agent",
            second.username,
            "--locations",
            "2",
            "--confirm-synthetic",
            stdout=StringIO(),
        )

    assert locations_for(first, roles=[LocationGrant.Role.AGENT]).get().name == "Synthetic Store 01"
    assert (
        locations_for(second, roles=[LocationGrant.Role.AGENT]).get().name == "Synthetic Store 02"
    )
