"""Keep authorized visits, restriction precedence and spreadsheet safety separate."""

import csv
from io import StringIO

import pytest
from cryptography.fernet import Fernet
from django.urls import reverse
from django.utils import timezone
from test_visit_details import sign_in

from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    Organization,
    User,
    VisitExportRestriction,
)
from shift_manager.queue.models import Interaction, QueueEntry, VisitDetails


@pytest.mark.django_db
def test_export_scopes_restrictions_and_reviewed_consultation(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic A")
    other = Organization.objects.create(name="Synthetic B")
    first = Location.objects.create(organization=parent, name="Synthetic North")
    second = Location.objects.create(organization=parent, name="Synthetic South")
    outside = Location.objects.create(organization=other, name="Synthetic West")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    agent = User.objects.create_user(username="synthetic-agent")
    peer = User.objects.create_user(username="synthetic-peer")
    cross_org = User.objects.create_user(username="synthetic-foreign")
    for store, user in [
        (first, agent),
        (second, agent),
        (outside, agent),
        (first, peer),
        (outside, cross_org),
    ]:
        LocationGrant.objects.create(location=store, user=user, role=LocationGrant.Role.AGENT)

    now = timezone.now()
    day = {"day": now.date().isoformat()}
    for number, (store, user) in enumerate(
        [(first, agent), (first, peer), (second, agent), (outside, agent)], 1
    ):
        entry = QueueEntry.objects.create(
            location=store, number=number, created_by=user, arrived_at=now
        )
        intervention = Interaction.objects.create(
            entry=entry, agent=user, started_at=now, ended_at=now
        )
        VisitDetails.objects.create(
            entry=entry,
            document_type="dni",
            document_number=f"FICTIONAL-{number}",
            notes=" \t=SUM(1,2)",
            email="fictional@example.invalid",
            phone="+000000000",
        )
        if number == 1:
            individual = reverse("my-visit", args=[first.pk, intervention.pk])

    client = sign_in(agent)
    url = reverse("export-my-visits", args=[first.pk])
    settings_url = reverse("export-restrictions", args=[parent.pk])
    assert client.get(url, secure=True).status_code == 405
    assert client.post(settings_url, {"scope": "organization"}, secure=True).status_code == 404
    response = client.post(url, day, secure=True)
    assert response.status_code == 200 and "no-store" in response.headers["Cache-Control"]
    assert response.headers["Content-Disposition"].startswith("attachment;")
    rows = list(csv.DictReader(StringIO(response.content.decode())))
    assert len(rows) == 1
    assert rows[0]["Document number"] == "FICTIONAL-1"
    assert rows[0]["Phone"] == "'+000000000"
    assert rows[0]["Notes"] == "' \t=SUM(1,2)"
    assert b"FICTIONAL-2" not in response.content
    assert b"FICTIONAL-3" not in response.content
    assert b"FICTIONAL-4" not in response.content
    assert client.post(url, {"day": "invalid"}, secure=True).status_code == 400

    expired = sign_in(root, age=301)
    assert expired.post(settings_url, {"scope": "organization"}, secure=True).status_code == 403
    operator = sign_in(root)
    assert (
        operator.post(
            settings_url, {"scope": "user", "username": cross_org.username}, secure=True
        ).status_code
        == 400
    )
    assert (
        operator.post(
            settings_url, {"scope": "location", "location": outside.pk}, secure=True
        ).status_code
        == 400
    )
    for restriction in (
        {"scope": "organization"},
        {"scope": "location", "location": first.pk},
        {"scope": "user", "username": agent.username},
    ):
        assert operator.post(settings_url, restriction, secure=True).status_code == 302
        assert client.post(url, day, secure=True).status_code == 403
        assert b"FICTIONAL-1" in client.get(individual, secure=True).content

    org_deny = VisitExportRestriction.objects.get(organization=parent, location=None, user=None)
    lift = reverse("lift-export-restriction", args=[parent.pk, org_deny.pk])
    assert operator.post(lift, secure=True).status_code == 302
    assert client.post(url, day, secure=True).status_code == 403  # store + user restriction remain
    assert (
        client.post(reverse("export-my-visits", args=[second.pk]), day, secure=True).status_code
        == 403
    )
    assert (
        client.post(reverse("export-my-visits", args=[outside.pk]), day, secure=True).status_code
        == 200
    )
    org_deny.refresh_from_db()
    assert org_deny.lifted_by == root and org_deny.lifted_at is not None

    for policy in VisitExportRestriction.objects.filter(organization=parent, lifted_at=None):
        assert (
            operator.post(
                reverse("lift-export-restriction", args=[parent.pk, policy.pk]), secure=True
            ).status_code
            == 302
        )
    parent.hidden_visit_fields = ["email"]
    parent.save(update_fields=["hidden_visit_fields"])
    assert b"fictional@example.invalid" not in client.post(url, day, secure=True).content

    client.handler.enforce_csrf_checks = True
    assert client.post(url, day, secure=True).status_code == 403
    client.handler.enforce_csrf_checks = False
    LocationGrant.objects.filter(location=first, user=agent).delete()
    assert client.post(url, day, secure=True).status_code == 403
