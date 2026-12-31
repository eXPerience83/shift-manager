"""Synthetic standalone task storage and local retention boundaries."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest
from cryptography.fernet import Fernet
from django.db import IntegrityError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from test_visit_retention import journal as journal_fixture
from test_visit_retention import resume

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.queue import privacy_journal, retention
from shift_manager.queue.models import (
    Interaction,
    QueueEntry,
    StandaloneTask,
    StandaloneTaskDetails,
    StandaloneTaskEvent,
    VisitDetails,
)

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
