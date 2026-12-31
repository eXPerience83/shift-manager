"""Synthetic coverage of the private coordination calculation."""

from datetime import UTC, date, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from test_visit_details import sign_in

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.permissions import locations_for
from shift_manager.queue import coordination
from shift_manager.queue.coordination import _location_summary, direct_summary
from shift_manager.queue.models import Interaction, QueueEntry, VisitDetails
from shift_manager.queue.report_access import ReportVerificationRequired

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("count", [1, 34])
def test_authorized_aggregate_and_constant_query_count(count):
    organization = Organization.objects.create(name="Synthetic organization")
    other = Organization.objects.create(name="Synthetic outside")
    coordinator = User.objects.create_user(username="synthetic-coordinator")
    agent = User.objects.create_user(username="synthetic-agent")
    receiver = User.objects.create_user(username="synthetic-receiver")
    stores = [
        Location.objects.create(
            organization=organization, name=f"Synthetic {i:02}", timezone_name="Europe/Madrid"
        )
        for i in range(count)
    ]
    outside = Location.objects.create(organization=other, name="Synthetic outside")
    for store in stores:
        LocationGrant.objects.create(
            user=coordinator, location=store, role=LocationGrant.Role.COORDINATOR
        )
    LocationGrant.objects.create(
        user=coordinator, location=stores[0], role=LocationGrant.Role.AGENT
    )
    LocationGrant.objects.create(
        user=coordinator, location=outside, role=LocationGrant.Role.COORDINATOR
    )
    now = datetime(2026, 12, 4, 0, 30, tzinfo=UTC)
    boundary = datetime(2026, 12, 3, 23, tzinfo=UTC)

    def entry(number, arrived, *, store=None, reason=""):
        return QueueEntry.objects.create(
            location=store or stores[0],
            number=number,
            created_by=agent,
            arrived_at=arrived,
            inactive_reason=reason,
        )

    entry(1, boundary)
    entry(2, boundary - timedelta(seconds=1))
    entry(3, boundary, reason="absent")
    entry(4, boundary, reason="cancelled")
    active = entry(5, boundary)
    Interaction.objects.create(entry=active, agent=agent, started_at=boundary)
    VisitDetails.objects.create(entry=active, notes="Synthetic private sentinel")
    transferred = entry(6, boundary - timedelta(minutes=10))
    Interaction.objects.create(
        entry=transferred,
        agent=receiver,
        started_at=boundary - timedelta(minutes=5),
        ended_at=boundary,
        transferred=True,
    )
    Interaction.objects.create(
        entry=transferred,
        agent=receiver,
        started_at=boundary,
        ended_at=boundary + timedelta(minutes=1),
    )
    previous = entry(7, boundary - timedelta(minutes=10))
    Interaction.objects.create(
        entry=previous,
        agent=receiver,
        started_at=boundary - timedelta(minutes=5),
        ended_at=boundary - timedelta(seconds=1),
    )
    entry(1, boundary, store=outside)
    scope = locations_for(coordinator, roles=[LocationGrant.Role.COORDINATOR]).filter(
        organization=organization
    )
    with CaptureQueriesContext(connection) as queries:
        rows = list(_location_summary(scope, date(2026, 12, 4), date(2026, 12, 4), now))
    assert len(queries) == 1
    assert len(rows) == count
    assert next(row for row in rows if row["pk"] == stores[0].pk) == {
        "pk": stores[0].pk,
        "name": stores[0].name,
        "waiting": 1,
        "active": 1,
        "closed": 1,
    }
    assert all(
        (row["waiting"], row["active"], row["closed"]) == (0, 0, 0)
        for row in rows
        if row["pk"] != stores[0].pk
    )
    with CaptureQueriesContext(connection) as queries:
        expanded = list(_location_summary(scope, date(2026, 12, 3), date(2026, 12, 4), now))
    assert len(queries) == 1
    assert next(row for row in expanded if row["pk"] == stores[0].pk)["closed"] == 2


@pytest.mark.django_db(transaction=True)
def test_direct_scope_rechecks_role_report_policy_and_organization(settings, monkeypatch):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    actor = User.objects.create_user(username="synthetic-coordinator")
    organization = Organization.objects.create(name="Synthetic", report_mode=1)
    outside = Organization.objects.create(name="Other", report_mode=1)
    primary = Location.objects.create(organization=organization, name="Synthetic North")
    other = Location.objects.create(organization=organization, name="Synthetic South")
    admin = Location.objects.create(organization=organization, name="Synthetic West")
    external = Location.objects.create(organization=outside, name="External North")
    role = LocationGrant.Role
    for location in [primary, other, external]:
        LocationGrant.objects.create(user=actor, location=location, role=role.COORDINATOR)
    LocationGrant.objects.create(user=actor, location=admin, role=role.LOCATION_ADMIN)
    client = sign_in(actor)
    request = client.get(reverse("location-queue", args=[primary.pk]), secure=True).wsgi_request
    day = date(2026, 12, 31)
    expected = [primary.pk, other.pk]
    assert [row["pk"] for row in direct_summary(request, primary.pk, day, day)] == expected
    with pytest.raises(PermissionDenied):
        direct_summary(request, admin.pk, day, day)
    with pytest.raises(PermissionDenied):
        direct_summary(request, primary.pk, day, day + timedelta(days=31))
    Organization.objects.filter(pk=organization.pk).update(report_mode=3, report_revision=1)
    with pytest.raises(ReportVerificationRequired):
        direct_summary(request, primary.pk, day, day)
    Organization.objects.filter(pk=organization.pk).update(report_mode=1, report_revision=2)
    query = coordination._location_summary

    def revoke(*args, **kwargs):
        result = query(*args, **kwargs)
        LocationGrant.objects.filter(location=other, user=actor).delete()
        return result

    monkeypatch.setattr(coordination, "_location_summary", revoke)
    with pytest.raises(PermissionDenied):
        direct_summary(request, primary.pk, day, day)
    assert [row["pk"] for row in direct_summary(request, primary.pk, day, day)] == [primary.pk]
