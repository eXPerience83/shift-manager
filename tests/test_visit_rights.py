"""Synthetic rights requests and retention scheduling on the existing privacy lane."""

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from io import StringIO

import pytest
from cryptography.fernet import Fernet
from django.core.management import CommandError, call_command
from django.urls import reverse
from django.utils import timezone
from test_visit_details import sign_in
from test_visit_retention import journal as _journal_fixture
from test_visit_retention import resume, saved_visit

from shift_manager.accounts.management.commands.recover_access import _write
from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    LocationGrantEvent,
    Organization,
    User,
)
from shift_manager.accounts.recovery import _reconcile_follow_ups
from shift_manager.queue import privacy_journal, retention
from shift_manager.queue.follow_up import pending_interventions
from shift_manager.queue.models import (
    Interaction,
    QueueEntry,
    QueueEvent,
    ServiceCategory,
    VisitDetails,
    VisitPrivacyAudit,
    VisitPrivacyCheckpoint,
)
from shift_manager.queue.service import (
    QueueConflict,
    change_queue_disposition,
    enqueue,
    expire_unserved_batch,
    start_service,
)

journal = _journal_fixture


def records():
    organization = Organization.objects.create(name="Synthetic organization", report_mode=1)
    store = Location.objects.create(organization=organization, name="Synthetic store")
    agent = User.objects.create_user(username="synthetic-commercial")
    return organization, store, agent


def run(action, *args):
    output = StringIO()
    call_command("visit_privacy", action, *map(str, args), stdout=output)
    return output.getvalue()


def test_reference_publication_retains_unconfirmed_bytes(tmp_path, monkeypatch):
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    path = directory / "reference.json"

    def fail_after_publication(_descriptor):
        if path.exists():
            raise OSError("Synthetic directory sync failure")

    with monkeypatch.context() as override:
        override.setattr("os.fsync", fail_after_publication)
        with pytest.raises(CommandError, match="durability is unconfirmed"):
            _write(path, b"synthetic recovery reference")
    assert path.read_bytes() == b"synthetic recovery reference"
    with pytest.raises(FileExistsError):
        _write(path, b"replacement")
    assert path.read_bytes() == b"synthetic recovery reference"


@pytest.mark.django_db
def test_journal_comparison_retries_a_concurrent_checkpoint(journal, settings, monkeypatch):
    organization, store, agent = records()
    visit, _ = saved_visit(store, agent, timezone.now())
    with privacy_journal.journal(writing=True) as db:
        identity, _ = privacy_journal.head(db)
        revision = privacy_journal.append(db, organization.pk, [visit], "restrict")
    settings.RECOVERY_PROFILE = "protected"
    settings.VISIT_PRIVACY_JOURNAL_ID = identity
    settings.VISIT_PRIVACY_MIN_REVISION = "0"
    assert not privacy_journal.current()

    head = privacy_journal.head

    def advance_checkpoint(db):
        state = head(db)
        VisitPrivacyCheckpoint.objects.filter(pk=1).update(revision=revision)
        return state

    monkeypatch.setattr(privacy_journal, "head", advance_checkpoint)
    assert privacy_journal.current()


@pytest.mark.django_db
def test_rights_commands_validate_scope_and_use_private_files(journal, settings):
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    organization, store, agent = records()
    outside = Organization.objects.create(name="Unrelated synthetic organization")
    visit, _ = saved_visit(store, agent, timezone.now(), customer_name="Fictional original")
    folder = journal / "case"
    folder.mkdir(mode=0o700)
    correction = folder / "update.json"
    correction.write_text(json.dumps({"customer_name": "Fictional amended"}))
    correction.chmod(0o600)
    destination = folder / "copy.json"

    with pytest.raises(CommandError, match="No matching closed"):
        run("access", outside.pk, visit.pk, "--output", destination)
    with pytest.raises(CommandError, match="No matching closed"):
        run("rectify", outside.pk, visit.pk, "--input", correction)
    assert not destination.exists()
    assert run("access", organization.pk, visit.pk, "--output", destination) == ""
    assert destination.stat().st_mode & 0o777 == 0o600
    before = json.loads(destination.read_text())
    assert before["details"]["customer_name"] == "Fictional original"
    with pytest.raises(CommandError, match="Existing files are preserved"):
        run("access", organization.pk, visit.pk, "--output", destination)

    run("restrict", organization.pk, visit.pk)
    assert (
        run("rectify", organization.pk, visit.pk, "--input", correction).strip()
        == "rectify: applied"
    )
    run("rectify", organization.pk, visit.pk, "--input", correction)  # Idempotent.
    detail = VisitDetails.objects.get(entry=visit)
    assert detail.customer_name == "Fictional amended"
    assert detail.privacy == VisitDetails.Privacy.RESTRICTED
    assert VisitPrivacyAudit.objects.filter(action="rectify").count() == 1
    assert json.loads(destination.read_text()) == before

    for invalid_text in ("Fictional\x00name", "Fictional\ud800"):
        correction.write_text(json.dumps({"customer_name": invalid_text}))
        with pytest.raises(CommandError, match="invalid values"):
            run("rectify", organization.pk, visit.pk, "--input", correction)
    assert VisitPrivacyCheckpoint.objects.get().revision == 2

    correction.write_text(json.dumps({"document_type": "cif", "next_contact": "2026-12-10"}))
    with pytest.raises(CommandError, match="invalid values"):
        run("rectify", organization.pk, visit.pk, "--input", correction)
    correction.write_text(
        json.dumps(
            {
                "document_type": "cif",
                "customer_type": "business",
                "next_contact": "2026-12-10",
                "follow_up": True,
            }
        )
    )
    run("rectify", organization.pk, visit.pk, "--input", correction)
    detail.refresh_from_db()
    assert detail.document_type == "cif" and detail.next_contact == date(2026, 12, 10)
    assert detail.follow_up
    run("release", organization.pk, visit.pk)
    assert VisitDetails.objects.get(entry=visit).privacy == VisitDetails.Privacy.ORDINARY
    run("block", organization.pk, visit.pk)
    with pytest.raises(CommandError, match="legal block cannot be lifted"):
        run("release", organization.pk, visit.pk)
    with pytest.raises(CommandError, match="eligible for"):
        run("rectify", organization.pk, visit.pk, "--input", correction)
    with pytest.raises(CommandError, match="eligible for"):
        run("access", organization.pk, visit.pk, "--output", folder / "held.json")
    with pytest.raises(CommandError, match="approved disposal"):
        run("erase", organization.pk, visit.pk)
    run("erase", organization.pk, visit.pk, "--dispose-block")
    assert not VisitDetails.objects.filter(entry=visit).exists()
    assert VisitPrivacyAudit.objects.filter(action="dispose").count() == 1


@pytest.mark.django_db
def test_carrier_export_without_catalog_only_uses_visible_snapshots(journal, settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    organization, store, agent = records()
    LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    now = timezone.now()
    visit, final = saved_visit(store, agent, now, notes="Synthetic")
    peer = User.objects.create_user(username="synthetic-peer")
    LocationGrant.objects.create(location=store, user=peer, role=LocationGrant.Role.AGENT)
    saved_visit(store, peer, now, carrier="name:Outside scope")
    saved_visit(store, agent, now, carrier="other", privacy=VisitDetails.Privacy.RESTRICTED)
    client = sign_in(agent)
    export = reverse("export-my-visits", args=[store.pk])
    day = {"day": now.date().isoformat()}

    def csv_content():
        response = client.post(export, day, secure=True)
        assert response.status_code == 200
        assert b"Outside scope" not in response.content and b"Other carrier" not in response.content
        return response.content

    assert b"Telephone carrier" not in csv_content()
    assert (
        retention.protect(organization, visit.pk, "rectify", proposed={"carrier": "unknown"})
        == "applied"
    )
    detail = reverse("my-visit", args=[store.pk, final.pk])
    assert b"Unknown carrier" in client.get(detail, secure=True).content
    visible = csv_content()
    assert b"Telephone carrier" in visible and b"Unknown carrier" in visible

    organization.hidden_visit_fields = ["carrier"]
    organization.save(update_fields=["hidden_visit_fields"])
    hidden = csv_content()
    assert b"Telephone carrier" not in hidden and b"Unknown carrier" not in hidden
    organization.hidden_visit_fields = []
    organization.visit_retention_months = 1
    organization.save(update_fields=["hidden_visit_fields", "visit_retention_months"])
    old = now - timedelta(days=70)
    saved_visit(store, agent, old, carrier="unknown")
    day["day"] = old.date().isoformat()
    expired = csv_content()
    assert b"Telephone carrier" not in expired and b"Unknown carrier" not in expired


@pytest.mark.django_db
def test_replay_prevents_old_values_and_scrubs_erased_corrections(journal, settings, client):
    correct_key = settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    organization, store, agent = records()
    now = timezone.now()
    retained, _ = saved_visit(store, agent, now, document_number="FICTIONAL-OLD")
    erased, _ = saved_visit(store, agent, now, customer_name="Fictional original")
    released, _ = saved_visit(store, agent, now, notes="Example released")
    retention.protect(
        organization,
        retained.pk,
        "rectify",
        proposed={
            "document_type": VisitDetails.DocumentType.OTHER,
            "document_number": "FICTIONAL-NEW",
            "carrier": "unknown",
            "next_contact": "2027-01-02",
        },
    )
    retention.protect(organization, retained.pk, "restrict")
    retention.protect(
        organization, erased.pk, "rectify", proposed={"customer_name": "Fictional erased"}
    )
    retention.protect(organization, erased.pk, "restrict")
    retention.protect(organization, erased.pk, "erase")
    retention.protect(organization, released.pk, "restrict")
    retention.protect(organization, released.pk, "release")
    with privacy_journal.journal() as db:
        payload = db.execute(
            "SELECT payload FROM privacy_operations WHERE action='rectify' AND entry=?",
            (retained.pk,),
        ).fetchone()[0]
        assert b"FICTIONAL-NEW" not in payload
        assert db.execute(
            "SELECT payload FROM privacy_operations WHERE action='rectify' AND entry=?",
            (erased.pk,),
        ).fetchone() == (None,)

    # Reconstruct a backup taken before each operation without rewinding the journal.
    VisitPrivacyCheckpoint.objects.update(revision=0)
    VisitDetails.objects.filter(entry=retained).update(
        document_type="",
        document_number="FICTIONAL-OLD",
        privacy=VisitDetails.Privacy.ORDINARY,
        next_contact=None,
        carrier="",
    )
    VisitDetails.objects.create(entry=erased, customer_name="Fictional original")
    assert client.get(reverse("ready")).status_code == 503
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    with pytest.raises(CommandError, match="correction key does not match"):
        resume(7)
    assert client.get(reverse("ready")).status_code == 503
    assert VisitPrivacyCheckpoint.objects.get().revision == 0

    settings.VISIT_PRIVACY_CORRECTION_KEY = correct_key
    resume(7)
    resume(7)
    assert client.get(reverse("ready")).status_code == 200
    updated = VisitDetails.objects.get(entry=retained)
    assert updated.document_type == VisitDetails.DocumentType.OTHER
    assert updated.document_number == "FICTIONAL-NEW" and updated.next_contact == date(2027, 1, 2)
    assert updated.carrier == "unknown"
    assert updated.privacy == VisitDetails.Privacy.RESTRICTED
    assert not VisitDetails.objects.filter(entry=erased).exists()
    assert VisitDetails.objects.get(entry=released).privacy == VisitDetails.Privacy.ORDINARY
    assert VisitPrivacyAudit.objects.filter(action="replay").count() == 1


@pytest.mark.django_db
def test_replay_applies_only_final_note_value_within_database_limit(journal, settings):
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    organization, store, agent = records()
    visit, _ = saved_visit(store, agent, timezone.now(), notes="Original note")
    with privacy_journal.journal(writing=True) as db:
        identity, _ = privacy_journal.head(db)
        privacy_journal.append(db, organization.pk, [visit], "rectify", fields={"notes": "a" * 10})
        privacy_journal.append(db, organization.pk, [visit], "rectify", fields={"notes": "b" * 501})
        latest = privacy_journal.append(
            db, organization.pk, [visit], "rectify", fields={"notes": "c" * 500}
        )
    VisitPrivacyCheckpoint.objects.update(revision=0, journal_id=identity)

    resume(latest)

    assert VisitDetails.objects.get(entry=visit).notes == "c" * 500
    assert VisitPrivacyCheckpoint.objects.get().revision == latest
    audit = VisitPrivacyAudit.objects.get(action="replay")
    assert audit.count == 3


@pytest.mark.django_db
@pytest.mark.parametrize(
    "restore_open, restrict_first", [(False, False), (False, True), (True, True)]
)
def test_replay_requires_original_detail_row_for_correction(
    journal, settings, client, restore_open, restrict_first
):
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    organization, store, agent = records()
    closed = timezone.now()
    visit, intervention = saved_visit(store, agent, closed, customer_name="Fictional original")
    if restrict_first:
        retention.protect(organization, visit.pk, "restrict")
    retention.protect(
        organization, visit.pk, "rectify", proposed={"customer_name": "Fictional corrected"}
    )
    revision = 2 if restrict_first else 1

    VisitPrivacyCheckpoint.objects.update(revision=0)
    VisitDetails.objects.filter(entry=visit).delete()
    if restore_open:
        intervention.ended_at = None
        intervention.save(update_fields=["ended_at"])
    with pytest.raises(CommandError, match="cannot receive .* correction"):
        resume(revision)
    assert VisitPrivacyCheckpoint.objects.get().revision == 0
    assert not VisitDetails.objects.filter(entry=visit).exists()
    assert client.get(reverse("ready")).status_code == 503

    # A compatible backup already contains the closure and the details.
    intervention.ended_at = closed
    intervention.save(update_fields=["ended_at"])
    VisitDetails.objects.create(
        entry=visit, customer_name="Fictional original", notes="Fictional note"
    )
    resume(revision)
    resume(revision)
    detail = VisitDetails.objects.get(entry=visit)
    assert detail.customer_name == "Fictional corrected"
    assert detail.notes == "Fictional note"
    assert detail.privacy == (
        VisitDetails.Privacy.RESTRICTED if restrict_first else VisitDetails.Privacy.ORDINARY
    )
    assert client.get(reverse("ready")).status_code == 200


@pytest.mark.django_db
def test_daily_expiry_is_off_by_default_and_reuses_all_organization_policies(journal, settings):
    first, store, agent = records()
    first.visit_retention_months = 1
    first.save(update_fields=["visit_retention_months"])
    second = Organization.objects.create(
        name="Another synthetic organization", visit_retention_months=2
    )
    unset = Organization.objects.create(name="No policy")
    ancient = datetime(2026, 1, 31, 12, tzinfo=UTC)
    visits = [saved_visit(store, agent, ancient)[0]]
    for organization in (second, unset):
        location = Location.objects.create(organization=organization, name="Synthetic South")
        visits.append(saved_visit(location, agent, ancient)[0])
    waiting = QueueEntry.objects.create(
        location=visits[2].location, created_by=agent, number=2, arrived_at=ancient
    )
    with pytest.raises(CommandError, match="Automatic visit expiry is disabled"):
        run("expire-daily")
    waiting.refresh_from_db()
    assert not waiting.inactive_reason
    assert VisitDetails.objects.count() == 3
    settings.VISIT_PRIVACY_DAILY_ENABLED = True
    first_pass = run("expire-daily")
    assert first_pass.count("count=1") == 2 and "Unserved tickets expired: 1." in first_pass
    waiting.refresh_from_db()
    assert waiting.inactive_reason == QueueEntry.InactiveReason.EXPIRED
    retry = run("expire-daily")
    assert retry.count("count=0") == 2 and "Unserved tickets expired: 0." in retry
    assert list(VisitDetails.objects.values_list("entry_id", flat=True)) == [visits[2].pk]
    applied = VisitPrivacyAudit.objects.filter(count=1).order_by("organization_id")
    assert [audit.months for audit in applied] == [1, 2]
    assert len({audit.cutoff for audit in applied}) == 1


@pytest.mark.django_db
def test_previous_journal_format_preserves_its_identity_and_revision(tmp_path, settings):
    organization, store, agent = records()
    visit, _ = saved_visit(store, agent, timezone.now())
    directory = tmp_path / "old-journal"
    directory.mkdir(mode=0o700)
    path = directory / "journal.sqlite3"
    settings.VISIT_PRIVACY_JOURNAL = str(path)
    identity = "1" * 32
    with sqlite3.connect(path) as old:
        old.executescript("""
            CREATE TABLE metadata (id TEXT NOT NULL);
            CREATE TABLE operations (
                revision INTEGER PRIMARY KEY, organization INTEGER NOT NULL,
                entry INTEGER NOT NULL, arrived_at TEXT NOT NULL, action TEXT NOT NULL
            );
            """)
        old.execute("INSERT INTO metadata VALUES (?)", (identity,))
        old.execute(
            "INSERT INTO operations VALUES (1, ?, ?, ?, 'restrict')",
            (
                organization.pk,
                visit.pk,
                visit.arrived_at.isoformat(),
            ),
        )
    path.chmod(0o600)
    with pytest.raises(CommandError, match="confirmed identity"):
        run("replay", "--expected-revision", 1, "--expected-journal", "0" * 32)
    with pytest.raises(CommandError, match="Confirm the independent journal identity"):
        resume(1)
    run("replay", "--expected-revision", 1, "--expected-journal", identity)
    assert VisitPrivacyCheckpoint.objects.get().journal_id == identity
    assert VisitDetails.objects.get(entry=visit).privacy == VisitDetails.Privacy.RESTRICTED
    with privacy_journal.journal() as db:
        assert privacy_journal.head(db) == (identity, 1)
        assert db.execute("PRAGMA user_version").fetchone() == (2,)

        # The previous reader and writer both depend on this table. It must
        # disappear on upgrade so downgrading won't bypass correction replay.
        with pytest.raises(sqlite3.OperationalError, match="no such table"):
            db.execute("SELECT MAX(revision) FROM operations")


@pytest.mark.django_db
def test_rectification_and_replay_preserve_ineligible_follow_up(journal, settings):
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    organization, store, agent = records()
    LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    now = timezone.now()
    visit, intervention = saved_visit(store, agent, now)

    def eligible():
        return pending_interventions(
            Interaction.objects.filter(pk=intervention.pk), store, organization, now
        ).exists()

    retention.protect(
        organization,
        visit.pk,
        "rectify",
        proposed={"follow_up": True, "next_contact": "2028-02-29"},
    )
    assert VisitDetails.objects.get(entry=visit).follow_up
    assert not eligible()
    VisitPrivacyCheckpoint.objects.update(revision=0)
    VisitDetails.objects.filter(entry=visit).update(follow_up=False, next_contact=None)
    resume(1)
    restored = VisitDetails.objects.get(entry=visit)
    assert restored.follow_up and restored.next_contact == date(2028, 2, 29)
    assert not eligible()
    retention.protect(
        organization,
        visit.pk,
        "rectify",
        proposed={"phone": "+12025550123", "notes": "Confirm synthetic delivery"},
    )
    assert eligible()
    retention.protect(organization, visit.pk, "rectify", proposed={"phone": ""})
    assert VisitDetails.objects.get(entry=visit).follow_up
    assert not eligible()


@pytest.mark.django_db
def test_rectification_does_not_restore_withdrawn_follow_up_access(journal, settings):
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    organization, store, agent = records()
    grant = LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    visit, _ = saved_visit(store, agent, timezone.now(), follow_up=True)
    retention.protect(organization, visit.pk, "rectify", proposed={"follow_up": False})
    assert VisitDetails.objects.get(entry=visit).follow_up_grant is None
    LocationGrantEvent.objects.create(
        location=store, actor=agent, subject=agent, action=LocationGrantEvent.Action.REVOKED
    )
    grant.delete()
    LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    retention.protect(organization, visit.pk, "rectify", proposed={"follow_up": True})
    detail = VisitDetails.objects.get(entry=visit)
    assert detail.follow_up and detail.follow_up_grant_id is None


@pytest.mark.django_db
@pytest.mark.parametrize("reference", [{}, {"pending_follow_ups": ["a" * 64]}])
@pytest.mark.parametrize("pending", [True, False])
def test_unproven_recovery_assignment_survives_correction_and_replay(
    journal, settings, reference, pending
):
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    organization, store, agent = records()
    LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    visit, _ = saved_visit(store, agent, timezone.now(), follow_up=pending)
    _reconcile_follow_ups(reference)
    flags = (False, True) if pending else (True,)
    for flag in flags:
        assert (
            retention.protect(organization, visit.pk, "rectify", proposed={"follow_up": flag})
            == "applied"
        )
    details = VisitDetails.objects.get(entry=visit)
    assert details.follow_up and details.follow_up_grant_id is None
    assert details.follow_up_unverified
    VisitPrivacyCheckpoint.objects.update(revision=0)
    resume(len(flags))
    details.refresh_from_db()
    assert details.follow_up and details.follow_up_grant_id is None


@pytest.mark.django_db
def test_hidden_company_number_stays_private_after_partial_rectification(journal, settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    organization, store, agent = records()
    LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    organization.hidden_visit_fields = ["customer_type"]
    organization.save(update_fields=["hidden_visit_fields"])
    closed = timezone.now()
    visit, intervention = saved_visit(
        store,
        agent,
        closed,
        customer_type="business",
        document_type="cif",
        document_number="A00000000",
        notes="Synthetic next action",
        follow_up=True,
    )
    assert (
        retention.protect(organization, visit.pk, "rectify", proposed={"document_type": ""})
        == "applied"
    )
    client = sign_in(agent)
    history = reverse("my-visits", args=[store.pk])
    detail = reverse("my-visit", args=[store.pk, intervention.pk])
    export = reverse("export-my-visits", args=[store.pk])
    result = client.post(history, {"customer": "A00000000"}, secure=True)
    assert result.status_code == 200 and result.context["page"].paginator.count == 0
    assert client.get(history + "?pending=1", secure=True).context["page"].paginator.count == 0
    for response in (
        client.get(detail, secure=True),
        client.post(export, {"day": closed.date().isoformat()}, secure=True),
    ):
        assert response.status_code == 200
        assert b"Synthetic next action" in response.content
        assert b"A00000000" not in response.content
    visit.details.refresh_from_db()
    assert visit.details.document_type == "" and visit.details.document_number == "A00000000"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["cancel", "expiry"])
def test_arrival_erasure_is_replayed_without_resurrecting_a_name(journal, operation):
    org, store, actor = records()
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    now = timezone.now()
    waiting = QueueEntry.objects.create(
        location=store,
        number=1,
        created_by=actor,
        arrived_at=now if operation == "cancel" else now - timedelta(days=1),
    )
    VisitDetails.objects.create(entry=waiting, customer_name="Fictional waiting")
    occupied = QueueEntry.objects.create(
        location=store, number=2, created_by=actor, arrived_at=now - timedelta(days=1)
    )
    Interaction.objects.create(entry=occupied, agent=actor, started_at=occupied.arrived_at)
    VisitDetails.objects.create(entry=occupied, customer_name="Fictional active")
    if operation == "cancel":
        change_queue_disposition(
            actor, store.pk, entry_id=waiting.pk, action=QueueEvent.Action.CANCEL
        )
    else:
        assert expire_unserved_batch(store.pk) == 1
    assert not VisitDetails.objects.filter(entry=waiting).exists()
    assert not waiting.interactions.exists()
    assert VisitDetails.objects.get(entry=occupied).customer_name == "Fictional active"
    assert VisitPrivacyCheckpoint.objects.get().revision == 1
    with privacy_journal.journal() as db:
        assert db.execute("SELECT entry, action, payload FROM privacy_operations").fetchall() == [
            (waiting.pk, "erase", None)
        ]
    # Restore a synthetic snapshot from before the operation.
    QueueEntry.objects.filter(pk=waiting.pk).update(inactive_reason="")
    VisitDetails.objects.create(entry=waiting, customer_name="Fictional waiting")
    VisitPrivacyCheckpoint.objects.update(revision=0)
    assert not privacy_journal.current()
    resume(1)
    assert not VisitDetails.objects.filter(entry=waiting).exists()
    assert VisitDetails.objects.get(entry=occupied).customer_name == "Fictional active"
    assert privacy_journal.current()
    resume(1)
    assert not VisitDetails.objects.filter(entry=waiting).exists()


@pytest.mark.django_db(transaction=True)
def test_arrival_erase_fails_closed_when_journal_or_details_are_ambiguous(journal, monkeypatch):
    _, store, actor = records()
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    waiting = QueueEntry.objects.create(location=store, number=1, created_by=actor)
    details = VisitDetails.objects.create(entry=waiting, customer_name="Fictional waiting")

    def cancel():
        change_queue_disposition(
            actor, store.pk, entry_id=waiting.pk, action=QueueEvent.Action.CANCEL
        )

    details.privacy = VisitDetails.Privacy.BLOCKED
    details.save(update_fields=["privacy"])
    with pytest.raises(QueueConflict):
        cancel()
    details.privacy = VisitDetails.Privacy.ORDINARY
    details.save(update_fields=["privacy"])

    def fail(*args, **kwargs):
        raise privacy_journal.JournalError("Synthetic unavailable journal")

    with monkeypatch.context() as override:
        override.setattr(privacy_journal, "append", fail)
        with pytest.raises(QueueConflict):
            cancel()
    waiting.refresh_from_db()
    assert not waiting.inactive_reason and not waiting.events.exists()
    assert VisitDetails.objects.get(entry=waiting).customer_name == "Fictional waiting"
    assert VisitPrivacyCheckpoint.objects.get().revision == 0


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("final_name", ["", "Fictional corrected"])
def test_finish_does_not_restore_a_removed_arrival_name(journal, settings, final_name):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization, store, actor = records()
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    reason = ServiceCategory.objects.create(organization=organization, name="Synthetic reason")
    client = sign_in(actor)
    original = "Fictional arrival"
    ticket = enqueue(actor, store.pk, category=str(reason.pk), customer_name=original)
    active = start_service(actor, store.pk, entry_id=ticket.pk)
    route = reverse("close-visit-details", args=[store.pk, ticket.pk, active.pk])
    page = client.get(route, secure=True)
    assert page.context["form"]["customer_name"].value() == original
    response = client.post(
        route,
        {"revision": page.context["revision"], "category": reason.pk, "customer_name": final_name},
        secure=True,
    )
    assert response.status_code == 302
    assert VisitPrivacyCheckpoint.objects.get().revision == 1
    assert list(VisitDetails.objects.values_list("customer_name", flat=True)) == (
        [final_name] if final_name else []
    )
    # Restore a snapshot with the original name while the service was active.
    VisitDetails.objects.filter(entry=ticket).delete()
    Interaction.objects.filter(pk=active.pk).update(ended_at=None)
    VisitDetails.objects.create(entry=ticket, customer_name=original)
    VisitPrivacyCheckpoint.objects.update(revision=0)
    assert client.get(route, secure=True).status_code == 503
    resume(1)
    restored = client.get(route, secure=True)
    assert restored.status_code == 200 and original not in restored.text
    assert not VisitDetails.objects.filter(entry=ticket).exists()
    assert Interaction.objects.get(pk=active.pk).ended_at is None
