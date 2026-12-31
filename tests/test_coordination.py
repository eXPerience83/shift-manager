"""Synthetic coverage of the private coordination calculation."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pyotp
import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied
from django.db import connection, connections
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from test_visit_details import sign_in

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    Organization,
    Territory,
    TerritoryEvent,
    TerritoryGrant,
    User,
)
from shift_manager.accounts.permissions import locations_for
from shift_manager.queue import coordination
from shift_manager.queue.coordination import _historical_closures, _location_summary
from shift_manager.queue.models import Interaction, QueueEntry, VisitDetails
from shift_manager.queue.report_access import (
    ReportVerificationRequired,
    coordination_locations,
    coordination_scope,
    issue_coordination_proof,
    report_scope,
)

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
    url = reverse("coordination", args=[primary.pk])
    day = {"day": "2026-12-31"}
    response = client.get(url, day, secure=True)
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert [row["pk"] for row in response.context["rows"]] == [primary.pk, other.pk]
    assert "External North" not in response.text and "Synthetic West" not in response.text
    assert url in client.get(reverse("daily-report", args=[primary.pk]), secure=True).text
    assert client.get(reverse("coordination", args=[admin.pk]), secure=True).status_code == 403
    assert client.post(url, secure=True).status_code == 405
    assert client.get(url, {**day, "end_day": "2027-01-31"}, secure=True).status_code == 400
    assert not client.get(url, {"store_name": "External"}, secure=True).context["rows"]
    filtered = client.get(url, {"store_name": "South"}, secure=True)
    assert [row["pk"] for row in filtered.context["rows"]] == [other.pk]
    assert reverse("location-queue", args=[other.pk]) in filtered.text
    Organization.objects.filter(pk=organization.pk).update(report_mode=3, report_revision=1)
    denied = client.get(url, day, secure=True)
    assert denied.status_code == 403 and "Synthetic South" not in denied.text
    assert reverse("verify-report", args=[primary.pk]) in denied.text
    Organization.objects.filter(pk=organization.pk).update(report_mode=1, report_revision=2)
    original = coordination.render

    def revoke(*args, **kwargs):
        result = original(*args, **kwargs)
        LocationGrant.objects.filter(location=other, user=actor).delete()
        return result

    monkeypatch.setattr(coordination, "render", revoke)
    denied = client.get(url, day, secure=True)
    assert denied.status_code == 403 and "Synthetic South" not in denied.text
    assert [row["pk"] for row in client.get(url, day, secure=True).context["rows"]] == [primary.pk]


@pytest.mark.parametrize("count", [1, 34])
def test_territory_totals_require_both_boundaries_and_keep_direct_overlap(count):
    org = Organization.objects.create(name="Synthetic")
    outside = Organization.objects.create(name="Outside")
    actor = User.objects.create_user(username="synthetic-coordinator")
    admin = User.objects.create_user(username="synthetic-root", is_superuser=True)
    agent = User.objects.create_user(username="synthetic-agent")
    territory = Territory.objects.create(organization=org, name="Synthetic East")
    allocated = [
        Location.objects.create(organization=org, name=f"Store {i:02}", territory=territory)
        for i in range(count)
    ]
    other = Location.objects.create(organization=outside, name="Outside store")
    LocationGrant.objects.create(user=actor, location=other, role=LocationGrant.Role.COORDINATOR)
    unassigned = Location.objects.create(organization=org, name="Unassigned")
    LocationGrant.objects.create(
        user=actor, location=unassigned, role=LocationGrant.Role.LOCATION_ADMIN
    )
    TerritoryGrant.objects.create(organization=org, user=actor, territory=territory)
    instant = datetime(2026, 12, 31, 12, tzinfo=UTC)
    grant = TerritoryEvent.objects.create(
        organization=org, actor=admin, subject=actor, territory=territory, action="grant"
    )
    TerritoryEvent.objects.filter(pk=grant.pk).update(at=instant)
    for index, store in enumerate(allocated):
        move = TerritoryEvent.objects.create(
            organization=org, actor=admin, location=store, territory=territory, action="move"
        )
        TerritoryEvent.objects.filter(pk=move.pk).update(at=instant + timedelta(seconds=index + 1))

    first = allocated[0]
    for number, second in enumerate((-1, 0, 1, 2), 1):
        ended = instant + timedelta(seconds=second)
        entry = QueueEntry.objects.create(
            location=first,
            number=number,
            created_by=agent,
            arrived_at=instant - timedelta(minutes=5),
        )
        Interaction.objects.create(
            entry=entry, agent=agent, started_at=entry.arrived_at, ended_at=ended
        )
        VisitDetails.objects.create(entry=entry, notes="Synthetic hidden sentinel")
    QueueEntry.objects.create(location=first, number=5, created_by=agent, arrived_at=instant)

    def totals():
        scope = coordination_locations(actor, org)
        with CaptureQueriesContext(connection) as queries:
            rows = list(
                _location_summary(
                    scope,
                    instant.date(),
                    instant.date(),
                    instant + timedelta(minutes=1),
                    derived=True,
                )
            )
        assert len(queries) == 1
        return {row["pk"]: row for row in rows}

    def history():
        scope = coordination_locations(actor, org)
        with CaptureQueriesContext(connection) as queries:
            groups = list(_historical_closures(scope, instant.date(), instant.date()))
        assert len(queries) == 1
        return {(row["known"], row["territory"]): row["closed"] for row in groups}

    rows = totals()
    assert history() == {(True, territory.pk): 1}
    assert set(rows) == {s.pk for s in allocated}
    assert rows[first.pk]["closed"] == 1 and rows[first.pk]["waiting"] == 0
    assert "Synthetic hidden sentinel" not in repr(rows)
    LocationGrant.objects.create(user=actor, location=first, role=LocationGrant.Role.COORDINATOR)
    rows = totals()
    assert len(rows) == count
    assert rows[first.pk]["closed"] == 4 and rows[first.pk]["waiting"] == 1
    assert history() == {(False, None): 2, (True, territory.pk): 2}
    unassigned_event = TerritoryEvent.objects.create(
        organization=org, actor=admin, location=first, previous=territory, action="move"
    )
    TerritoryEvent.objects.filter(pk=unassigned_event.pk).update(at=instant + timedelta(seconds=2))
    first.territory = None
    first.save(update_fields=["territory"])
    assert history() == {(False, None): 2, (True, territory.pk): 1, (True, None): 1}
    TerritoryGrant.objects.filter(user=actor).delete()
    assert list(totals()) == [first.pk]
    assert totals()[first.pk]["closed"] == 4
    LocationGrant.objects.filter(user=actor, location=first).delete()
    assert not totals()
    assert not history()


@pytest.mark.django_db(transaction=True)
def test_territory_report_proof_requires_active_authority_and_a_new_step(settings, monkeypatch):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    credential = secrets.token_urlsafe(24)
    actor = User.objects.create_user(username="synthetic-coordinator", password=credential)
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    organization = Organization.objects.create(name="Synthetic")
    store = Location.objects.create(organization=organization, name="Synthetic East")
    territory = Territory.objects.create(organization=organization, name="Central")
    store.territory = territory
    store.save(update_fields=["territory"])
    TerritoryGrant.objects.create(organization=organization, user=actor, territory=territory)
    TerritoryEvent.objects.create(
        organization=organization, actor=root, subject=actor, territory=territory, action="grant"
    )
    TerritoryEvent.objects.create(
        organization=organization, actor=root, location=store, territory=territory, action="move"
    )
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    seed, _ = enroll(actor)
    client = Client()
    assert client.post(
        reverse("sign-in"), {"username": actor.username, "password": credential}, secure=True
    ).url == reverse("factor")
    code = pyotp.TOTP(seed).at(now)
    assert client.post(reverse("factor"), {"code": code}, secure=True).url == reverse("home")
    home = client.get(reverse("home"), secure=True)
    assert home.url == reverse("queue-locations")
    request = home.wsgi_request
    url = reverse("territory-coordination", args=[organization.pk])
    verify = reverse("verify-coordination", args=[organization.pk])
    stores = client.get(home.url, secure=True)
    assert url.encode() in stores.content
    assert reverse("location-queue", args=[store.pk]).encode() not in stores.content
    challenge = client.get(url, secure=True)
    assert challenge.status_code == 403 and verify.encode() in challenge.content
    assert store.name.encode() not in challenge.content
    with pytest.raises(ReportVerificationRequired):
        coordination_scope(request, organization.pk)
    assert not issue_coordination_proof(request, organization.pk, code)
    now += timedelta(seconds=30)
    assert client.post(verify, {"code": pyotp.TOTP(seed).at(now)}, secure=True).url == url
    result = client.get(url, secure=True)
    assert result.status_code == 200 and store.name.encode() in result.content
    assert reverse("location-queue", args=[store.pk]).encode() not in result.content
    assert reverse("daily-report", args=[store.pk]).encode() not in result.content
    assert client.get(url, {"territory": territory.pk + 1000}, secure=True).status_code == 400
    assert client.get(url, {"territory": territory.pk}, secure=True).status_code == 200
    _, rows = coordination_scope(request, organization.pk)
    assert len(rows) == 1 and rows[0][0] == store.pk
    with pytest.raises(PermissionDenied):
        report_scope(request, store.pk)
    with pytest.raises(PermissionDenied):
        coordination_scope(request, organization.pk + 1000)
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.COORDINATOR)
    with pytest.raises(ReportVerificationRequired):
        report_scope(request, store.pk)
    with pytest.raises(ReportVerificationRequired):
        coordination_scope(request, organization.pk)
    now += timedelta(seconds=30)
    assert client.post(verify, {"code": pyotp.TOTP(seed).at(now)}, secure=True).url == url
    agent = User.objects.create_user(username="synthetic-agent")
    entry = QueueEntry.objects.create(location=store, created_by=agent, number=1, arrived_at=now)
    visit = Interaction.objects.create(entry=entry, agent=agent, started_at=now)
    history = coordination._historical_closures

    def close_visit():
        try:
            Interaction.objects.filter(pk=visit.pk).update(ended_at=now)
        finally:
            connections.close_all()

    def close_between_queries(*args):
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(close_visit).result(timeout=10)
        return history(*args)

    monkeypatch.setattr(coordination, "_historical_closures", close_between_queries)
    row = client.get(url, secure=True).context["rows"][0]
    assert row["direct"] and row["active"] == 1 and row["closed"] == 0
    monkeypatch.setattr(coordination, "_historical_closures", history)
    filtered = client.get(url, {"territory": territory.pk}, secure=True)
    assert not filtered.context["rows"][0]["direct"]
    assert filtered.context["closed_total"] == 1

    render = coordination.render

    def withdraw(*args, **kwargs):
        response = render(*args, **kwargs)
        TerritoryGrant.objects.filter(user=actor).delete()
        return response

    monkeypatch.setattr(coordination, "render", withdraw)
    denied = client.get(url, secure=True)
    assert denied.status_code == 403 and store.name.encode() not in denied.content
    LocationGrant.objects.filter(user=actor).delete()
    with pytest.raises(PermissionDenied):
        coordination_scope(request, organization.pk)
