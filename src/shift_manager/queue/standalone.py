"""Independent tasks under the same store lock and privacy policy as visit follow-ups."""

from json import dumps
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from shift_manager.accounts.models import LocationGrant, Organization
from shift_manager.accounts.permissions import grants_for
from shift_manager.queue import privacy_journal
from shift_manager.queue.details import (
    FIELD_LABELS,
    PrivateVisitReporter,
    StandaloneTaskForm,
    TaskScheduleForm,
)
from shift_manager.queue.field_policy import effective_hidden_fields
from shift_manager.queue.follow_up import (
    ordinary_tasks,
    pending_tasks,
    task_creation_allowed,
    visit_return,
)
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
    if (
        "next_contact" in effective_hidden_fields(organization)
        or not pending_tasks(task.location, organization, now, user=user)
        .filter(pk=task.pk)
        .exists()
    ):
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


def _revision(request, grant, organization, task):
    values = [
        request.session.session_key,
        request.user.pk,
        grant.pk,
        grant.location_id,
        sorted(organization.hidden_visit_fields),
        organization.visit_retention_months,
        (task.pk, task.revision) if task else None,
    ]
    return salted_hmac("queue.independent-task", dumps(values), algorithm="sha256").hexdigest()


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
def task_action(request, location_id, task_id=None):
    request.exception_reporter_filter = PrivateVisitReporter()
    try:
        return _task_action(request, location_id, task_id)
    except QueueConflict:
        return HttpResponse(_("The task has changed. Check the current details."), status=409)
    except DatabaseError:
        return HttpResponse(_("Visit details are temporarily unavailable."), status=503)


@transaction.atomic
def _task_action(request, location_id, task_id):
    store, organization, grant = _agent_scope(request.user, location_id)
    hidden = effective_hidden_fields(organization)
    origin, return_url = visit_return(store, hidden, request.GET)
    if origin not in ("agenda", "pending"):
        origin, return_url = visit_return(store, hidden, {"origin": "pending"})
    now = timezone.now()
    today = now.astimezone(ZoneInfo(store.timezone_name)).date()
    task = None
    if task_id is not None:
        task = ordinary_tasks(store, organization, now).filter(pk=task_id, assignee=grant).first()
        if task is None:
            raise PermissionDenied
    revision = _revision(request, grant, organization, task)
    writing = request.method == "POST"
    if writing and not constant_time_compare(revision, request.POST.get("revision", "")):
        raise QueueConflict
    context = {"store": store, "origin": origin, "return_url": return_url, "revision": revision}
    if task is None:
        if not task_creation_allowed(organization):
            raise PermissionDenied
        if writing:
            task_id, form = create_task(request.user, location_id, request.POST)
            if task_id is not None:
                return redirect(return_url)
        else:
            form = StandaloneTaskForm(organization=organization, created_on=today, today=today)
        context["form"] = form
    else:
        details = task.details
        eligible = (
            pending_tasks(store, organization, now, user=request.user).filter(pk=task.pk).exists()
        )
        if writing:
            action = request.POST.get("action")
            if action == "resolve":
                resolve_task(request.user, location_id, task.pk, task.revision)
                return redirect(return_url)
            if action != "reschedule":
                raise Http404
            form = reschedule_task(request.user, location_id, task.pk, task.revision, request.POST)
            if form.is_valid():
                return redirect(return_url)
            context["form"] = form
        elif eligible and "next_contact" not in hidden:
            context["form"] = TaskScheduleForm(
                organization=organization,
                created_on=task.created_on,
                today=today,
                initial={
                    "next_contact": details.next_contact,
                    "contact_time": details.contact_time,
                },
            )
        hidden = effective_hidden_fields(organization, details)
        if task.created_by_id != request.user.pk:
            hidden.update({"customer_type", "customer_name"})
        fields = {
            "customer_type": details.get_customer_type_display(),
            "customer_name": details.customer_name,
            "document_type": details.get_document_type_display(),
            "document_number": details.document_number,
            "phone": details.phone,
            "notes": details.notes,
        }
        context.update(
            task=task,
            detail_values=[
                (FIELD_LABELS[key], value)
                for key, value in fields.items()
                if eligible and key not in hidden and value
            ],
        )
    return render(request, "queue/independent_task.html", context, status=400 if writing else 200)
