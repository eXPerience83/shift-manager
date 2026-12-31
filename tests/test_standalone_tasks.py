"""Synthetic standalone task storage and local retention boundaries."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.queue.models import (
    Interaction,
    QueueEntry,
    StandaloneTask,
    StandaloneTaskDetails,
    StandaloneTaskEvent,
)


@pytest.fixture
def assignment(db):
    org = Organization.objects.create(name="Synthetic", visit_retention_months=1)
    store = Location.objects.create(
        organization=org, name="Synthetic East", timezone_name="Europe/Madrid"
    )
    actor = User.objects.create_user(username="synthetic-commercial")
    return LocationGrant.objects.create(location=store, user=actor, role=LocationGrant.Role.AGENT)


def new_task(grant):
    created_at = datetime(2028, 1, 30, 23, 30, tzinfo=UTC)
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
    assert task.created_on == date(2028, 1, 31)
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
