"""Synthetic standalone task storage and local retention boundaries."""

from datetime import UTC, date, datetime, time, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from test_visit_retention import journal as journal_fixture
from test_visit_retention import resume

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.recovery import RecoveryError, _reconcile_tasks, _task_authority
from shift_manager.queue import privacy_journal, retention
from shift_manager.queue.follow_up import has_unresolved_assignment_work, ordinary_tasks
from shift_manager.queue.models import (
    Interaction,
    QueueEntry,
    StandaloneTask,
    StandaloneTaskDetails,
    StandaloneTaskEvent,
    VisitDetails,
    VisitPrivacyCheckpoint,
)
from shift_manager.queue.service import QueueConflict
from shift_manager.queue.standalone import create_task, reschedule_task, resolve_task

journal = journal_fixture


@pytest.fixture
def assignment(db):
    org = Organization.objects.create(name="Synthetic", visit_retention_months=1)
    store = Location.objects.create(
        organization=org, name="Synthetic East", timezone_name="Europe/Madrid"
    )
    actor = User.objects.create_user(username="synthetic-commercial")
    return LocationGrant.objects.create(location=store, user=actor, role=LocationGrant.Role.AGENT)


def new_task(grant):
    created_at = datetime(2024, 1, 30, 23, 30, tzinfo=UTC)
    zone = grant.location.timezone_name
    return StandaloneTask.objects.create(
        location=grant.location,
        created_by=grant.user,
        created_at=created_at,
        created_on=created_at.astimezone(ZoneInfo(zone)).date(),
        origin_zone=zone,
        assignee=grant,
    )


@pytest.mark.django_db
def test_independent_task_preserves_attribution_and_rejects_invalid_details(assignment):
    task = new_task(assignment)
    assert task.created_on == date(2024, 1, 31)
    for fields in (
        {"notes": "x" * 501},
        {"contact_time": time(12, 30)},
        {"document_type": "cif", "customer_type": "residential"},
        {"privacy": 4},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            StandaloneTaskDetails.objects.create(task=task, **fields)
    StandaloneTaskDetails.objects.create(
        task=task, notes="Confirm synthetic delivery", phone="+12025550123"
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        StandaloneTask.objects.filter(pk=task.pk).update(status=StandaloneTask.Status.RESOLVED)
    creator = assignment.user
    assignment.delete()
    task.refresh_from_db()
    assert task.assignee_id is None and task.created_by == creator
    assert task.status == StandaloneTask.Status.OPEN
    assert not QueueEntry.objects.exists()
    assert not Interaction.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_empty_upgrade_and_guarded_task_downgrade(assignment):
    before = ("queue", "0014_follow_up_assignment")
    executor = MigrationExecutor(connection)
    leaves = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate([before])
        MigrationExecutor(connection).migrate(leaves)
        assert not StandaloneTask.objects.exists()
        task = new_task(assignment)
        StandaloneTaskEvent.objects.create(
            task=task,
            actor=assignment.user,
            subject=assignment.user,
            action=StandaloneTaskEvent.Action.CREATED,
        )
        with pytest.raises(IrreversibleError, match="standalone tasks"):
            MigrationExecutor(connection).migrate([before])
        assert StandaloneTask.objects.get(pk=task.pk).created_by == assignment.user
        assert StandaloneTaskEvent.objects.get(task=task).actor == assignment.user
    finally:
        MigrationExecutor(connection).migrate(leaves)


@pytest.mark.django_db
def test_task_journal_replay_separates_same_id_visit_and_task(assignment, journal, settings):
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    task = new_task(assignment)
    StandaloneTaskDetails.objects.create(task=task, customer_name="Synthetic task name")
    visit = QueueEntry.objects.create(
        pk=task.pk,
        created_by=assignment.user,
        number=1,
        location=assignment.location,
        arrived_at=task.created_at,
    )
    Interaction.objects.create(
        entry=visit,
        agent=assignment.user,
        started_at=task.created_at,
        ended_at=task.created_at,
    )
    VisitDetails.objects.create(entry=visit, customer_name="Synthetic visit name")
    organization_id = assignment.location.organization_id
    with privacy_journal.journal(writing=True) as db:
        privacy_journal.append(
            db,
            organization_id,
            [visit],
            "rectify",
            fields={"customer_name": "Synthetic visit correction"},
        )
        privacy_journal.append_tasks(
            db,
            organization_id,
            [task],
            "rectify",
            fields={"customer_name": "Synthetic task correction"},
        )
        privacy_journal.append_tasks(db, organization_id, [task], "erase")
        assert db.execute(
            "SELECT kind, payload IS NULL FROM privacy_operations WHERE action='rectify' ORDER BY revision"
        ).fetchall() == [("visit", 0), ("task", 1)]
    assert not privacy_journal.current()
    resume(3)
    assert VisitDetails.objects.get(entry=visit).customer_name == "Synthetic visit correction"
    assert not StandaloneTaskDetails.objects.filter(task=task).exists()
    task.refresh_from_db()
    assert task.status == StandaloneTask.Status.ERASED and task.assignee_id is None
    resume(3)
    assert StandaloneTaskEvent.objects.filter(task=task).count() == 1
    assert privacy_journal.current()


@pytest.mark.django_db
def test_task_journal_checks_identity_and_holds(assignment, journal, settings):
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    task = new_task(assignment)
    StandaloneTaskDetails.objects.create(task=task, customer_name="Synthetic original")
    organization_id = assignment.location.organization_id
    with privacy_journal.journal(writing=True) as db:
        privacy_journal.append_tasks(
            db, organization_id, [task], "rectify", fields={"customer_name": "Synthetic corrected"}
        )
        privacy_journal.append_tasks(db, organization_id, [task], "block")
    other = Location.objects.create(
        organization=assignment.location.organization, name="Synthetic second"
    )
    StandaloneTask.objects.filter(pk=task.pk).update(location=other)
    with pytest.raises(privacy_journal.JournalError, match="does not match"):
        retention.replay(2)
    assert not privacy_journal.current()
    StandaloneTask.objects.filter(pk=task.pk).update(location=assignment.location)
    resume(2)
    details = StandaloneTaskDetails.objects.get(task=task)
    assert details.privacy == VisitDetails.Privacy.BLOCKED
    assert details.customer_name == "Synthetic corrected"
    assert privacy_journal.current()


@pytest.mark.django_db
def test_task_expiry_uses_origin_day_preserves_holds_and_replays(assignment, journal):
    organization = assignment.location.organization
    open_task = new_task(assignment)
    resolved = new_task(assignment)
    resolved.status = StandaloneTask.Status.RESOLVED
    resolved.assignee = None
    resolved.save(update_fields=["assignee", "status"])
    held = new_task(assignment)
    StandaloneTaskDetails.objects.create(task=open_task, notes="Synthetic undated")
    StandaloneTaskDetails.objects.create(task=resolved, next_contact=date(2024, 3, 5))
    StandaloneTaskDetails.objects.create(task=held, privacy=VisitDetails.Privacy.BLOCKED)
    cutoff = datetime(2024, 2, 28, 23, tzinfo=UTC)

    def expire(at, *options):
        output = StringIO()
        call_command(
            "visit_privacy",
            "expire-tasks",
            str(organization.pk),
            "--cutoff",
            at.isoformat(),
            *options,
            stdout=output,
        )
        return output.getvalue()

    assert "count=0" in expire(cutoff - timedelta(seconds=1))
    assert "count=2" in expire(cutoff)
    assert StandaloneTaskDetails.objects.count() == 3
    with pytest.raises(CommandError, match="reviewed preview"):
        expire(cutoff, "--apply", "--expected-months", "2")
    options = ("--apply", "--expected-months", "1")
    assert "count=2" in expire(cutoff, *options)
    assert "count=0" in expire(cutoff, *options)
    assert list(StandaloneTaskDetails.objects.values_list("task_id", flat=True)) == [held.pk]
    assert (
        StandaloneTask.objects.filter(status=StandaloneTask.Status.EXPIRED, assignee=None).count()
        == 2
    )
    assert (
        StandaloneTaskEvent.objects.filter(action=StandaloneTaskEvent.Action.EXPIRED).count() == 2
    )
    assert not QueueEntry.objects.exists() and not Interaction.objects.exists()
    assert privacy_journal.current()

    # Simulate the earlier database with the later journal preserved.
    authority = _task_authority()
    StandaloneTask.objects.filter(pk=open_task.pk).update(
        status="open", assignee=assignment, revision=0
    )
    StandaloneTaskDetails.objects.create(task=open_task, notes="Synthetic stale detail")
    VisitPrivacyCheckpoint.objects.update(revision=0)
    resume(2)
    open_task.refresh_from_db()
    assert open_task.assignee_id is None and open_task.status == StandaloneTask.Status.EXPIRED
    assert _task_authority() == authority
    assert not StandaloneTaskDetails.objects.filter(task=open_task).exists()
    assert StandaloneTaskDetails.objects.filter(task=held).exists()


@pytest.mark.django_db
def test_task_expiry_rejects_mismatched_creation_boundary(assignment, journal):
    task = new_task(assignment)
    StandaloneTaskDetails.objects.create(task=task, notes="Synthetic")
    StandaloneTask.objects.filter(pk=task.pk).update(created_on=date(2024, 1, 30))
    with pytest.raises(privacy_journal.JournalError, match="creation boundary"):
        retention.expire(assignment.location.organization, tasks=True)
    assert StandaloneTaskDetails.objects.filter(task=task).exists()


@pytest.mark.django_db
def test_task_rights_preserve_holds_and_release_cannot_restore_expired_details(
    assignment, journal, settings
):
    settings.VISIT_PRIVACY_CORRECTION_KEY = Fernet.generate_key().decode("ascii")
    task = new_task(assignment)
    organization = assignment.location.organization
    other = Organization.objects.create(name="Synthetic external")
    StandaloneTaskDetails.objects.create(task=task, customer_name="Synthetic")
    with pytest.raises(privacy_journal.JournalError, match="No matching task"):
        retention.access_task(other, task.pk)
    with pytest.raises(privacy_journal.JournalError, match="No matching task"):
        retention.protect_task(other, task.pk, "erase")
    with pytest.raises(privacy_journal.JournalError):
        retention.protect_task(organization, task.pk, "rectify", proposed={"carrier": "other"})
    assert retention.protect_task(organization, task.pk, "restrict") == "applied"
    assert (
        retention.protect_task(
            organization, task.pk, "rectify", proposed={"customer_name": "Synthetic corrected"}
        )
        == "applied"
    )
    assert (
        retention.access_task(organization, task.pk)["details"]["customer_name"]
        == "Synthetic corrected"
    )
    assert retention.protect_task(organization, task.pk, "release") == "applied"
    assert not StandaloneTaskDetails.objects.filter(task=task).exists()
    task.refresh_from_db()
    assert task.assignee_id is None and task.status == StandaloneTask.Status.ERASED
    assert privacy_journal.current()

    blocked = new_task(assignment)
    StandaloneTaskDetails.objects.create(task=blocked, notes="Synthetic")
    call_command(
        "visit_privacy", "block", str(organization.pk), str(blocked.pk), "--task", stdout=StringIO()
    )
    with pytest.raises(privacy_journal.JournalError):
        retention.access_task(organization, blocked.pk)
    for action in ("release", "erase"):
        with pytest.raises(privacy_journal.JournalError):
            retention.protect_task(organization, blocked.pk, action)
    assert StandaloneTaskDetails.objects.get(task=blocked).privacy == VisitDetails.Privacy.BLOCKED
    assert (
        retention.protect_task(organization, blocked.pk, "erase", dispose_block=True) == "applied"
    )
    assert not StandaloneTaskDetails.objects.filter(task=blocked).exists()
    assert privacy_journal.current()


@pytest.mark.django_db
def test_recovery_rechecks_task_lifetime_and_holder_without_contact_data(assignment):
    task = new_task(assignment)
    StandaloneTaskDetails.objects.create(task=task, customer_name="Synthetic privacy sentinel")
    store = assignment.location
    organization = store.organization
    organization.visit_retention_months = 120
    organization.save(update_fields=["visit_retention_months"])
    current = _task_authority()
    assert "Synthetic privacy sentinel" not in repr(current)
    reference = {"standalone_tasks": current}
    _reconcile_tasks(reference)
    with pytest.raises(RecoveryError):
        _reconcile_tasks({})
    with pytest.raises(RecoveryError):
        _reconcile_tasks({"standalone_tasks": current * 2})
    StandaloneTask.objects.filter(pk=task.pk).update(assignee=None)
    with pytest.raises(RecoveryError):
        _reconcile_tasks(reference)
    StandaloneTask.objects.filter(pk=task.pk).update(assignee=assignment)
    organization.visit_retention_months = 1
    organization.save(update_fields=["visit_retention_months"])
    with pytest.raises(RecoveryError, match="expiry"):
        _reconcile_tasks(reference)
    StandaloneTaskDetails.objects.filter(task=task).update(privacy=VisitDetails.Privacy.BLOCKED)
    _reconcile_tasks({"standalone_tasks": _task_authority()})
    StandaloneTask.objects.filter(pk=task.pk).update(created_on=date(2024, 1, 30))
    with pytest.raises(RecoveryError, match="creation"):
        _task_authority()


@pytest.mark.django_db
def test_standalone_creation_and_resolution_use_only_active_store_authority(
    assignment, journal, monkeypatch
):
    agent = assignment.user
    store = assignment.location
    now = datetime(2024, 1, 30, 23, 30, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    data = {"notes": "Synthetic action", "phone": "+12025550123"}
    outside = Location.objects.create(organization=store.organization, name="Outside")
    with pytest.raises(PermissionDenied):
        create_task(agent, outside.pk, data)
    assert create_task(agent, store.pk, {**data, "notes": "!"})[0] is None
    assert not StandaloneTask.objects.exists()
    task_id, _ = create_task(agent, store.pk, data)
    task = StandaloneTask.objects.get(pk=task_id)
    assert task.created_on == date(2024, 1, 31)
    assert task.assignee == assignment
    assert has_unresolved_assignment_work(agent.pk, store)
    with pytest.raises(QueueConflict):
        resolve_task(agent, store.pk, task_id, 1)
    with pytest.raises(PermissionDenied):
        resolve_task(agent, outside.pk, task_id, 0)
    resolve_task(agent, store.pk, task_id, 0)
    task.refresh_from_db()
    assert task.status == StandaloneTask.Status.RESOLVED and task.assignee_id is None
    assert not has_unresolved_assignment_work(agent.pk, store)
    assert list(StandaloneTaskEvent.objects.values_list("action", flat=True)) == [
        "created",
        "resolved",
    ]
    assert not QueueEntry.objects.exists() and not Interaction.objects.exists()


@pytest.mark.django_db
def test_task_visibility_denies_expired_or_restricted_items_before_cleanup(assignment, journal):
    task = new_task(assignment)
    store = assignment.location
    org = store.organization
    details = StandaloneTaskDetails.objects.create(task=task, notes="Synthetic")
    boundary = datetime(2024, 2, 28, 23, tzinfo=UTC)
    assert ordinary_tasks(store, org, boundary - timedelta(seconds=1)).exists()
    assert not ordinary_tasks(store, org, boundary).exists()
    details.privacy = VisitDetails.Privacy.RESTRICTED
    details.save(update_fields=["privacy"])
    assert not ordinary_tasks(store, org, task.created_at).exists()
    assert has_unresolved_assignment_work(assignment.user_id, store)
    with pytest.raises(PermissionDenied):
        resolve_task(assignment.user, store.pk, task.pk, 0)
    assert StandaloneTaskDetails.objects.filter(task=task).exists()


@pytest.mark.django_db
def test_reschedule_preserves_original_lifetime_and_requires_current_assignment(
    assignment, journal, monkeypatch
):
    task = new_task(assignment)
    store = assignment.location
    agent = assignment.user
    now = task.created_at + timedelta(days=14)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    details = StandaloneTaskDetails.objects.create(
        task=task, notes="Synthetic", phone="+12025550123"
    )
    schedule = {"next_contact": "2024-02-29", "contact_time": "12:45"}
    warning = reschedule_task(agent, store.pk, task.pk, 0, schedule)
    assert "confirm_expiry" in warning.errors
    assert not StandaloneTaskEvent.objects.exists()
    schedule["confirm_expiry"] = warning.fields["confirm_expiry"].choices[0][0]
    assert reschedule_task(agent, store.pk, task.pk, 0, schedule).is_valid()
    details.refresh_from_db()
    assert details.next_contact == date(2024, 2, 29) and details.contact_time == time(12, 45)
    assert details.notes == "Synthetic" and details.phone == "+12025550123"
    with pytest.raises(QueueConflict):
        reschedule_task(agent, store.pk, task.pk, 0, {})
    with pytest.raises(QueueConflict):
        resolve_task(agent, store.pk, task.pk, 0)
    assert reschedule_task(agent, store.pk, task.pk, 1, {}).is_valid()
    details.refresh_from_db()
    assert details.next_contact is None and details.contact_time is None
    assert list(StandaloneTaskEvent.objects.values_list("action", flat=True)) == [
        "scheduled",
        "scheduled",
    ]
    store.organization.hidden_visit_fields = ["next_contact"]
    store.organization.save(update_fields=["hidden_visit_fields"])
    with pytest.raises(PermissionDenied):
        reschedule_task(agent, store.pk, task.pk, 2, schedule)
    store.organization.hidden_visit_fields = []
    store.organization.save(update_fields=["hidden_visit_fields"])
    now = datetime(2024, 2, 28, 23, tzinfo=UTC)
    with pytest.raises(PermissionDenied):
        reschedule_task(agent, store.pk, task.pk, 2, {})
