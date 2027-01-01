"""Keep authorized visits, restriction precedence and spreadsheet safety separate."""

import csv
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Event

import pytest
from cryptography.fernet import Fernet
from django.db import close_old_connections, connection, connections, transaction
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
from shift_manager.queue import exports
from shift_manager.queue.models import Interaction, QueueEntry, VisitDetails


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("language", "customer", "document", "business", "passport"),
    [
        ("en", "Customer type", "Document type", "Business", "Passport"),
        ("es", "Tipo de cliente", "Tipo de documento", "Empresa", "Pasaporte"),
    ],
)
def test_csv_matches_visible_choice_labels(
    settings, language, customer, document, business, passport
):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic", report_mode=1)
    store = Location.objects.create(
        organization=parent, name="Synthetic North", timezone_name="UTC"
    )
    agent = User.objects.create_user(username="synthetic-commercial")
    LocationGrant.objects.create(user=agent, location=store, role=LocationGrant.Role.AGENT)
    now = timezone.now()
    for number, (kind, identifier) in enumerate(
        [("passport", "SYNTH-42"), ("cif", "A00000000"), ("", "")], 1
    ):
        entry = QueueEntry.objects.create(
            location=store, number=number, created_by=agent, arrived_at=now
        )
        Interaction.objects.create(entry=entry, agent=agent, started_at=now, ended_at=now)
        VisitDetails.objects.create(
            entry=entry,
            customer_type="business" if kind else "",
            document_type=kind,
            document_number=identifier,
        )
    client = sign_in(agent)
    headers = {"Accept-Language": language}
    day = {"day": now.date().isoformat()}
    url = reverse("export-my-visits", args=[store.pk])
    first = Interaction.objects.get(entry__location=store, entry__number=1)
    detail = reverse("my-visit", args=[store.pk, first.pk])
    page = client.get(detail, secure=True, headers=headers)
    assert page.status_code == 200 and business in page.text and passport in page.text
    report = client.post(url, day, secure=True, headers=headers)
    assert report.status_code == 200
    rows = list(csv.DictReader(StringIO(report.text)))
    assert len(rows) == 3 and rows[2][document] == rows[2][customer] == ""
    assert rows[0][customer] == business and rows[0][document] == passport
    parent.hidden_visit_fields = ["customer_type"]
    parent.save(update_fields=["hidden_visit_fields"])
    hidden = client.post(url, day, secure=True, headers=headers)
    assert hidden.status_code == 200
    rows = list(csv.DictReader(StringIO(hidden.text)))
    assert customer not in rows[0] and rows[1][document] == ""
    assert "A00000000" not in hidden.text
    assert rows[0][document] == passport and "SYNTH-42" in hidden.text


@pytest.mark.django_db
def test_export_scopes_restrictions_and_reviewed_consultation(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic A", report_mode=1)
    other = Organization.objects.create(name="Synthetic B", report_mode=1)
    first = Location.objects.create(organization=parent, name="Synthetic North")
    second = Location.objects.create(organization=parent, name="Synthetic South")
    outside = Location.objects.create(organization=other, name="Synthetic West")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    agent = User.objects.create_user(username="synthetic-agent")
    peer = User.objects.create_user(username="synthetic-peer")
    cross_org = User.objects.create_user(username="synthetic-foreign")
    sibling = User.objects.create_user(username="synthetic-sibling")
    for store, user in [
        (first, agent),
        (second, sibling),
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
    sibling_client = sign_in(sibling)
    outside_client = sign_in(cross_org)
    sibling_url = reverse("export-my-visits", args=[second.pk])
    outside_url = reverse("export-my-visits", args=[outside.pk])
    for restriction in (
        {"scope": "organization"},
        {"scope": "location", "location": first.pk},
        {"scope": "user", "username": agent.username},
    ):
        assert operator.post(settings_url, restriction, secure=True).status_code == 302
        assert client.post(url, day, secure=True).status_code == 403
        assert b"FICTIONAL-1" in client.get(individual, secure=True).content
        assert sibling_client.post(sibling_url, day, secure=True).status_code == 403
        assert outside_client.post(outside_url, day, secure=True).status_code == 200

    org_deny = VisitExportRestriction.objects.get(organization=parent, location=None, user=None)
    lift = reverse("lift-export-restriction", args=[parent.pk, org_deny.pk])
    assert operator.post(lift, secure=True).status_code == 302
    assert client.post(url, day, secure=True).status_code == 403  # store + user restriction remain
    assert client.post(sibling_url, day, secure=True).status_code == 403
    assert client.post(outside_url, day, secure=True).status_code == 403
    assert sibling_client.post(sibling_url, day, secure=True).status_code == 200
    assert outside_client.post(outside_url, day, secure=True).status_code == 200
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


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "role", [LocationGrant.Role.COORDINATOR, LocationGrant.Role.LOCATION_ADMIN]
)
def test_operational_grants_do_not_authorize_personal_search_detail_or_export(settings, role):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic", report_mode=1)
    store = Location.objects.create(organization=parent, name="Synthetic North")
    reviewer = User.objects.create_user(username="synthetic-reviewer")
    actor = User.objects.create_user(username="synthetic-agent")
    LocationGrant.objects.create(location=store, user=reviewer, role=role)
    LocationGrant.objects.create(location=store, user=actor, role=LocationGrant.Role.AGENT)
    now = timezone.now()
    entry = QueueEntry.objects.create(location=store, created_by=actor, number=1, arrived_at=now)
    visit = Interaction.objects.create(entry=entry, agent=actor, started_at=now, ended_at=now)
    VisitDetails.objects.create(entry=entry, customer_name="Synthetic restricted probe")
    client = sign_in(reviewer)
    history = reverse("my-visits", args=[store.pk])
    detail = reverse("my-visit", args=[store.pk, visit.pk])
    export = reverse("export-my-visits", args=[store.pk])
    day = {"day": now.date().isoformat()}
    for hidden in ([], ["customer_name"]):
        parent.hidden_visit_fields = hidden
        parent.save(update_fields=["hidden_visit_fields"])
        report = client.get(reverse("daily-report", args=[store.pk]), day, secure=True)
        assert report.status_code == 200 and report.context["visits"]["completed"] == 1
        assert b"Synthetic restricted probe" not in report.content
        for response in (
            client.get(history, secure=True),
            client.post(history, {"customer": "restricted probe"}, secure=True),
            client.get(history, {"pending": "1"}, secure=True),
            client.get(detail, secure=True),
            client.post(detail, {"action": "resolve"}, secure=True),
            client.post(export, day, secure=True),
        ):
            assert response.status_code == 403
            assert b"Synthetic restricted probe" not in response.content


@pytest.mark.django_db(transaction=True)
def test_export_discards_response_and_attachment_after_grant_change(settings, monkeypatch):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    store = Location.objects.create(
        organization=Organization.objects.create(name="Synthetic", report_mode=1), name="North"
    )
    actor = User.objects.create_user(username="synthetic-commercial")
    grant = LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    client = sign_in(actor)
    original = exports._export_my_visits

    def change_grant(*args, **kwargs):
        result = original(*args, **kwargs)
        assert result[1].headers["Content-Disposition"].startswith("attachment;")
        grant.delete()
        LocationGrant.objects.create(
            user=actor, location=store, role=LocationGrant.Role.COORDINATOR
        )
        return result

    monkeypatch.setattr(exports, "_export_my_visits", change_grant)
    response = client.post(
        reverse("export-my-visits", args=[store.pk]),
        {"day": timezone.localdate().isoformat()},
        secure=True,
    )
    assert response.status_code == 403
    assert "Content-Disposition" not in response.headers
    assert not response.headers["Content-Type"].startswith("text/csv")


@pytest.mark.django_db(transaction=True)
def test_postgresql_serializes_export_and_new_store_restriction(settings, monkeypatch):
    assert connection.vendor == "postgresql"
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic A", report_mode=1)
    store = Location.objects.create(organization=parent, name="Synthetic North")
    actor = User.objects.create_user(username="synthetic-commercial")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    LocationGrant.objects.create(location=store, user=actor, role=LocationGrant.Role.AGENT)
    agent = sign_in(actor)
    admin = sign_in(root)
    entered = Event()
    lock_location = exports._location

    def mark_location_locked(*args, **kwargs):
        location = lock_location(*args, **kwargs)
        entered.set()
        return location

    def request_file():
        close_old_connections()
        try:
            return agent.post(
                reverse("export-my-visits", args=[store.pk]),
                {"day": timezone.localdate().isoformat()},
                secure=True,
            ).status_code
        finally:
            connections.close_all()

    monkeypatch.setattr(exports, "_location", mark_location_locked)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            Organization.objects.select_for_update(no_key=True).get(pk=parent.pk)
            result = pool.submit(request_file)
            assert entered.wait(10)
            response = admin.post(
                reverse("export-restrictions", args=[parent.pk]),
                {"scope": "location", "location": store.pk},
                secure=True,
            )
            assert response.status_code == 302
        assert result.result(timeout=10) == 403
    assert VisitExportRestriction.objects.filter(location=store, lifted_at=None).exists()
