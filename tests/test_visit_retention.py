"""Retention and replay use synthetic records without approving a production period."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from io import StringIO
from threading import Event
from time import monotonic, sleep

import pytest
from cryptography.fernet import Fernet
from django.core.management import CommandError, call_command
from django.db import DatabaseError, close_old_connections, connection, connections
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from django.utils import timezone
from test_visit_details import sign_in

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.queue import details, exports, privacy_journal, retention
from shift_manager.queue.models import (
    Interaction,
    QueueEntry,
    ServiceCategory,
    VisitDetails,
    VisitPrivacyAudit,
    VisitPrivacyCheckpoint,
)


def saved_visit(location, agent, closed, **fields):
    entry = QueueEntry.objects.create(
        location=location,
        number=location.queueentry_set.count() + 1,
        created_by=agent,
        arrived_at=closed - timedelta(minutes=10),
    )
    final = Interaction.objects.create(
        entry=entry,
        agent=agent,
        started_at=entry.arrived_at,
        ended_at=closed,
    )
    if fields.get("follow_up"):
        fields["follow_up_grant"] = LocationGrant.objects.filter(
            location=location, user=agent, role=LocationGrant.Role.AGENT
        ).first()
    VisitDetails.objects.create(entry=entry, **fields)
    return entry, final


@pytest.fixture
def journal(settings, tmp_path):
    directory = tmp_path / "independent"
    directory.mkdir(mode=0o700)
    settings.VISIT_PRIVACY_JOURNAL = str(directory / "privacy.sqlite3")
    call_command("visit_privacy", "initialize-journal", stdout=StringIO())
    resume(0)
    return directory


def resume(revision):
    call_command("visit_privacy", "replay", "--expected-revision", str(revision), stdout=StringIO())


def expiry(organization, cutoff, *options):
    output = StringIO()
    call_command(
        "visit_privacy",
        "expire",
        str(organization.pk),
        "--cutoff",
        cutoff.isoformat(),
        *options,
        stdout=output,
    )
    return output.getvalue()


def test_expiry_calendar():
    assert retention.expires_on(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert retention.expires_on(date(2025, 1, 31), 1) == date(2025, 2, 28)
    assert retention.expires_on(date(2025, 12, 31), 2) == date(2026, 2, 28)


@pytest.mark.django_db
def test_retention_settings_require_superadmin_recent_mfa(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(name="Synthetic", report_mode=1)
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    manager = User.objects.create_user(username="synthetic-manager")
    store = Location.objects.create(organization=organization, name="Synthetic store")
    LocationGrant.objects.create(
        location=store, user=manager, role=LocationGrant.Role.LOCATION_ADMIN
    )
    url = reverse("visit-retention", args=[organization.pk])
    assert sign_in(manager).post(url, {"visit_retention_months": 2}, secure=True).status_code == 404
    assert (
        sign_in(root, age=301).post(url, {"visit_retention_months": 2}, secure=True).status_code
        == 403
    )
    client = sign_in(root)
    assert client.post(url, {"visit_retention_months": 0}, secure=True).status_code == 400
    assert client.post(url, {"visit_retention_months": 2}, secure=True).status_code == 302
    assert client.post(url, {"visit_retention_months": 2}, secure=True).status_code == 302
    assert client.post(url, {"visit_retention_months": ""}, secure=True).status_code == 302
    assert list(VisitPrivacyAudit.objects.values_list("actor_id", "months", "action")) == [
        (root.pk, 2, "policy"),
        (root.pk, None, "policy"),
    ]


@pytest.mark.django_db
def test_preview_then_apply_uses_definitive_local_closure_and_rechecks_policy(journal):
    organization = Organization.objects.create(
        name="Synthetic", visit_retention_months=1, report_mode=1
    )
    other = Organization.objects.create(name="Other synthetic")
    madrid = Location.objects.create(
        organization=organization, name="Madrid", timezone_name="Europe/Madrid"
    )
    utc = Location.objects.create(organization=organization, name="UTC")
    outside = Location.objects.create(organization=other, name="Outside")
    agent = User.objects.create_user(username="synthetic-agent")

    closed = datetime(2026, 1, 31, 23, 30, tzinfo=UTC)
    cutoff = datetime(2026, 2, 28, 22, 59, tzinfo=UTC)
    local, _ = saved_visit(madrid, agent, closed)
    due, final = saved_visit(
        utc,
        agent,
        closed,
        customer_name="Fictional expiry",
        follow_up=True,
        next_contact=date(2027, 1, 1),
    )
    held, _ = saved_visit(utc, agent, closed, privacy=VisitDetails.Privacy.BLOCKED)
    external, _ = saved_visit(outside, agent, closed)
    future, active = saved_visit(utc, agent, closed)
    Interaction.objects.filter(pk=active.pk).update(ended_at=None)
    Interaction.objects.create(
        entry=due,
        agent=agent,
        transferred=True,
        started_at=closed - timedelta(minutes=9),
        ended_at=closed - timedelta(minutes=8),
    )

    with pytest.raises(CommandError, match="No retention period"):
        expiry(other, cutoff)
    assert "count=1" in expiry(organization, cutoff)
    assert VisitDetails.objects.count() == 5
    with pytest.raises(CommandError, match="reviewed preview"):
        expiry(organization, cutoff, "--apply", "--expected-months", "2")
    assert VisitPrivacyAudit.objects.count() == 0
    assert "count=1" in expiry(organization, cutoff, "--apply", "--expected-months", "1")
    assert "count=0" in expiry(organization, cutoff, "--apply", "--expected-months", "1")
    assert set(VisitDetails.objects.values_list("entry_id", flat=True)) == {
        local.pk,
        held.pk,
        external.pk,
        future.pk,
    }
    assert Interaction.objects.filter(pk=final.pk).exists()
    assert list(VisitPrivacyAudit.objects.values_list("action", "count")) == [
        ("expire", 1),
        ("expire", 0),
    ]


@pytest.mark.django_db
def test_rights_and_replay_hide_stale_data_from_all_ordinary_routes(settings, journal):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(name="Synthetic", report_mode=1)
    outside = Organization.objects.create(name="Different synthetic")
    store = Location.objects.create(organization=organization, name="Synthetic store")
    agent = User.objects.create_user(username="synthetic-agent")
    LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    now = timezone.now()
    exposed = {
        "customer_name": "Fictional private",
        "phone": "+12025550123",
        "notes": "Fictional note",
        "follow_up": True,
    }
    held, intervention = saved_visit(store, agent, now, **exposed)
    removed, _ = saved_visit(store, agent, now, **exposed)
    client = sign_in(agent)
    visits = reverse("my-visits", args=[store.pk])
    detail = reverse("my-visit", args=[store.pk, intervention.pk])
    export = reverse("export-my-visits", args=[store.pk])
    queue = reverse("location-queue", args=[store.pk])
    day = {"day": now.date().isoformat()}
    assert b"Fictional private" in client.get(detail, secure=True).content
    assert client.get(queue, secure=True).context["reminder"]["total"] == 2

    with pytest.raises(privacy_journal.JournalError, match="No matching"):
        retention.protect(outside, held.pk, "restrict")
    assert retention.protect(organization, held.pk, "restrict") == "applied"
    assert retention.protect(organization, held.pk, "block") == "applied"
    output = StringIO()
    call_command("visit_privacy", "block", organization.pk, held.pk, stdout=output)
    assert output.getvalue().strip() == "block: already-protected"
    with pytest.raises(privacy_journal.JournalError, match="approved disposal"):
        retention.protect(organization, held.pk, "erase")
    assert retention.protect(organization, removed.pk, "erase") == "applied"
    assert retention.protect(organization, removed.pk, "erase") == "no-details"
    assert VisitPrivacyCheckpoint.objects.get().revision == 3
    for response in (
        client.get(detail, secure=True),
        client.post(visits, {"customer": "Fictional"}, secure=True),
        client.get(visits, {"pending": "1"}, secure=True),
        client.post(export, day, secure=True),
    ):
        assert response.status_code == 200
        assert b"Fictional" not in response.content.replace(b'value="Fictional"', b"")
    assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 404

    # Reconstruct the contents and checkpoint of a database backup from before
    # the privacy actions while leaving the independent journal intact.
    VisitPrivacyCheckpoint.objects.update(revision=0)
    VisitDetails.objects.filter(entry=held).update(privacy=VisitDetails.Privacy.ORDINARY)
    VisitDetails.objects.create(entry=removed, **exposed)
    assert client.get(reverse("ready"), secure=True).status_code == 503
    assert client.get(detail, secure=True).status_code == 503
    assert client.get(queue, secure=True).context["reminder"] is None
    assert client.get(visits, {"pending": "1"}, secure=True).status_code == 503
    assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 503

    assert client.post(export, day, secure=True).status_code == 503
    with pytest.raises(CommandError, match="confirmed revision"):
        resume(2)
    resume(3)
    resume(3)
    assert VisitDetails.objects.get(entry=held).privacy == VisitDetails.Privacy.BLOCKED
    assert not VisitDetails.objects.filter(entry=removed).exists()
    assert client.get(reverse("ready"), secure=True).status_code == 200
    response = client.get(detail, secure=True)
    assert response.status_code == 200
    assert b"Fictional private" not in response.content
    assert client.get(queue, secure=True).context["reminder"]["total"] == 0
    assert VisitPrivacyAudit.objects.filter(action="replay").count() == 1
    settings.VISIT_PRIVACY_JOURNAL = ""
    assert client.get(detail, secure=True).status_code == 503
    assert client.get(reverse("ready"), secure=True).status_code == 503


@pytest.mark.django_db(transaction=True)
def test_downgrade_preserves_privacy_checkpoint_and_prevents_old_runtime_access(journal):
    assert "queue_visitdetails" not in connection.introspection.table_names()
    try:
        with pytest.raises(IrreversibleError, match="privacy protections"):
            MigrationExecutor(connection).migrate([("queue", "0005_visitdetails")])
    finally:
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())
    assert VisitPrivacyCheckpoint.objects.get().revision == 0


@pytest.mark.django_db
def test_failed_database_write_requires_replay_of_durable_erasure(journal, monkeypatch):
    organization = Organization.objects.create(name="Synthetic", report_mode=1)
    store = Location.objects.create(organization=organization, name="Synthetic store")
    agent = User.objects.create_user(username="synthetic-agent")
    entry, _ = saved_visit(store, agent, timezone.now(), notes="Fictional interrupted operation")

    def fail_write(*args):
        raise DatabaseError("Synthetic transaction failure.")

    with monkeypatch.context() as patch:
        patch.setattr(retention, "_update_details", fail_write)
        with pytest.raises(DatabaseError, match="Synthetic transaction failure"):
            retention.protect(organization, entry.pk, "erase")
    assert VisitDetails.objects.filter(entry=entry).exists()
    assert VisitPrivacyCheckpoint.objects.get().revision == 0
    assert not privacy_journal.current()
    assert not VisitPrivacyAudit.objects.exists()
    resume(1)
    assert privacy_journal.current()
    assert not VisitDetails.objects.filter(entry=entry).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("action", "state"),
    [("restrict", VisitDetails.Privacy.RESTRICTED), ("block", VisitDetails.Privacy.BLOCKED)],
)
def test_restore_before_closure_keeps_hold_and_allows_empty_completion(
    settings, journal, action, state
):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(name="Synthetic", report_mode=1)
    store = Location.objects.create(organization=organization, name="Synthetic store")
    agent = User.objects.create_user(username="synthetic-agent")
    LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    entry, intervention = saved_visit(store, agent, timezone.now(), notes="Fictional before hold")
    assert retention.protect(organization, entry.pk, action) == "applied"

    # Restore a snapshot from when this intervention was still open.
    VisitPrivacyCheckpoint.objects.update(revision=0)
    VisitDetails.objects.filter(entry=entry).delete()
    Interaction.objects.filter(pk=intervention.pk).update(ended_at=None)
    resume(1)
    resume(1)
    details = VisitDetails.objects.get(entry=entry)
    assert details.privacy == state
    assert details.notes == ""

    client = sign_in(agent)
    close_url = reverse("close-visit-details", args=[store.pk, entry.pk, intervention.pk])
    reason = ServiceCategory.objects.create(organization=organization, name="Synthetic reason")
    protected_form = client.get(close_url, secure=True)
    assert protected_form.status_code == 200
    assert b'name="category"' in protected_form.content
    assert b'name="notes"' not in protected_form.content
    assert client.post(close_url, {"notes": "Fictional recapture"}, secure=True).status_code == 409
    intervention.refresh_from_db()
    assert intervention.ended_at is None
    response = client.post(
        reverse("location-queue", args=[store.pk]),
        {"action": "finish", "entry": entry.pk, "interaction": intervention.pk},
        secure=True,
    )
    assert response.status_code == 302 and response.url == close_url
    intervention.refresh_from_db()
    assert intervention.ended_at is None
    assert (
        client.post(
            close_url,
            {"category": reason.pk, "revision": protected_form.context["revision"]},
            secure=True,
        ).status_code
        == 302
    )
    intervention.refresh_from_db()
    assert intervention.ended_at is not None
    details.refresh_from_db()
    assert details.privacy == state
    assert details.notes == ""


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["export", "reschedule"])
def test_postgresql_personal_operations_wait_for_erasure(settings, journal, monkeypatch, operation):
    assert connection.vendor == "postgresql"
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(name="Synthetic", report_mode=1)
    store = Location.objects.create(organization=organization, name="Synthetic store")
    agent = User.objects.create_user(username="synthetic-agent")
    LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    closed = timezone.now()
    entry, intervention = saved_visit(
        store, agent, closed, phone="+12025550123", notes="Fictional erase race", follow_up=True
    )
    client = sign_in(agent)
    if operation == "export":
        url = reverse("export-my-visits", args=[store.pk])
        target, payload, expected = exports, {"day": closed.date().isoformat()}, 200
    else:
        url = reverse("my-visit", args=[store.pk, intervention.pk])
        target = details
        payload, expected = {"action": "reschedule", "next_contact": "2028-02-29"}, 404
    written = Event()
    resume_write = Event()
    request_entered = Event()
    pids = {}
    append = privacy_journal.append
    lock_location = target._location

    def pause_after_append(*args, **kwargs):
        revision = append(*args, **kwargs)
        pids["erase"] = connection.connection.info.backend_pid
        written.set()
        assert resume_write.wait(15)
        return revision

    def erase():
        close_old_connections()
        try:
            retention.protect(organization, entry.pk, "erase")
        finally:
            connections.close_all()

    def capture_request_pid(*args, **kwargs):
        pids["request"] = connection.connection.info.backend_pid
        request_entered.set()
        return lock_location(*args, **kwargs)

    def post():
        close_old_connections()
        try:
            return client.post(url, payload, secure=True)
        finally:
            connections.close_all()

    def request_waits_for_erasure():
        deadline = monotonic() + 5
        with connection.cursor() as cursor:
            while monotonic() < deadline:
                cursor.execute(
                    "SELECT %s = ANY(pg_blocking_pids(%s))", [pids["erase"], pids["request"]]
                )
                if cursor.fetchone()[0]:
                    return True
                sleep(0.05)
        return False

    monkeypatch.setattr(privacy_journal, "append", pause_after_append)
    monkeypatch.setattr(target, "_location", capture_request_pid)
    with ThreadPoolExecutor(max_workers=2) as pool:
        erasing = pool.submit(erase)
        try:
            assert written.wait(10)
            requesting = pool.submit(post)
            assert request_entered.wait(10)
            assert request_waits_for_erasure()
        finally:
            resume_write.set()
        erasing.result(timeout=10)
        response = requesting.result(timeout=10)
    assert response.status_code == expected
    assert b"Fictional erase race" not in response.content
    assert not VisitDetails.objects.filter(entry=entry).exists()


@pytest.mark.django_db
def test_rectification_validates_new_identifiers_without_rewriting_history():
    from shift_manager.queue.retention import _correction

    blank = VisitDetails()
    with pytest.raises(privacy_journal.JournalError, match="invalid values"):
        _correction(blank, {"document_number": "FICT-42"})
    assert _correction(VisitDetails(document_number="FICT-42"), {"document_number": ""}) == {
        "document_number": ""
    }
    details = VisitDetails(document_type="dni", document_number="00000000X")
    assert _correction(details, {"notes": "Fictional correction"}) == {
        "notes": "Fictional correction"
    }
    assert details.document_number == "00000000X"
    with pytest.raises(privacy_journal.JournalError, match="invalid values"):
        _correction(details, {"document_number": "00000000Y"})
    with pytest.raises(privacy_journal.JournalError, match="invalid values"):
        _correction(details, {"phone": "letters"})
    assert _correction(
        details,
        {"document_type": "foreign_id", "document_number": "FI-15Ä", "phone": "00 44 7700 900123"},
    ) == {"document_type": "foreign_id", "document_number": "FI-15Ä", "phone": "+447700900123"}
