"""Independent tasks under the same store lock and privacy policy as visit follow-ups."""

from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from shift_manager.accounts.models import LocationGrant, Organization
from shift_manager.accounts.permissions import grants_for
from shift_manager.queue import privacy_journal
from shift_manager.queue.details import StandaloneTaskForm, TaskScheduleForm
from shift_manager.queue.field_policy import effective_hidden_fields
from shift_manager.queue.follow_up import ordinary_tasks
from shift_manager.queue.models import StandaloneTask, StandaloneTaskDetails, StandaloneTaskEvent
from shift_manager.queue.retention import TASK_FIELDS
from shift_manager.queue.service import QueueConflict, _location


def _agent_scope(user, location_id):
    store = _location(user, location_id, roles=[LocationGrant.Role.AGENT], lock=True)
    organization = Organization.objects.select_for_update(no_key=True).get(pk=store.organization_id)
    if (
        "follow_up" in effective_hidden_fields(organization)
        or (not organization.visit_retention_months and settings.RECOVERY_PROFILE != "synthetic")
        or not privacy_journal.current()
    ):
        raise PermissionDenied
    grant = grants_for(user).filter(location=store, role=LocationGrant.Role.AGENT).first()
    if grant is None:
        raise PermissionDenied
    return store, organization, grant


@transaction.atomic
@sensitive_variables("data", "form")
def create_task(user, location_id, data):
    store, organization, grant = _agent_scope(user, location_id)
    now = timezone.now()
    day = now.astimezone(ZoneInfo(store.timezone_name)).date()
    form = StandaloneTaskForm(data, organization=organization, created_on=day, today=day)
    if not form.is_valid():
        return None, form
    task = StandaloneTask.objects.create(
        location=store,
        created_by=user,
        created_at=now,
        created_on=day,
        origin_zone=store.timezone_name,
        assignee=grant,
    )
    StandaloneTaskDetails.objects.create(
        task=task,
        **{key: form.cleaned_data[key] for key in TASK_FIELDS if key in form.cleaned_data},
    )
    StandaloneTaskEvent.objects.create(
        task=task, actor=user, subject=user, action=StandaloneTaskEvent.Action.CREATED
    )
    return task.pk, form


def _open_task(user, location_id, task_id, revision):
    store, organization, grant = _agent_scope(user, location_id)
    now = timezone.now()
    task = ordinary_tasks(store, organization, now).filter(pk=task_id, assignee=grant).first()
    if task is None:
        raise PermissionDenied
    if task.revision != revision:
        raise QueueConflict("The task has changed.")
    return task, organization, now


@transaction.atomic
@sensitive_variables("data", "form", "details")
def reschedule_task(user, location_id, task_id, revision, data):
    task, organization, now = _open_task(user, location_id, task_id, revision)
    if "next_contact" in effective_hidden_fields(organization):
        raise PermissionDenied
    day = now.astimezone(ZoneInfo(task.origin_zone)).date()
    form = TaskScheduleForm(data, organization=organization, created_on=task.created_on, today=day)
    if form.is_valid():
        details = task.details
        details.next_contact = form.cleaned_data["next_contact"]
        details.contact_time = form.cleaned_data["contact_time"]
        details.save(update_fields=["next_contact", "contact_time"])
        task.revision += 1
        task.save(update_fields=["revision"])
        StandaloneTaskEvent.objects.create(
            task=task, actor=user, subject=user, action=StandaloneTaskEvent.Action.SCHEDULED
        )
    return form


@transaction.atomic
def resolve_task(user, location_id, task_id, revision):
    task, _, _ = _open_task(user, location_id, task_id, revision)
    task.status = StandaloneTask.Status.RESOLVED
    task.assignee = None
    task.revision += 1
    task.save(update_fields=["status", "assignee", "revision"])
    StandaloneTaskEvent.objects.create(
        task=task, actor=user, subject=user, action=StandaloneTaskEvent.Action.RESOLVED
    )
