"""Render authorized location queues and delegate transitions to the queue service."""

from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.db.models import Count, Exists, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe

from shift_manager.accounts.models import MAX_AGENT_ABSOLUTE_MINUTES
from shift_manager.accounts.permissions import coordination_organizations, grants_for, locations_for
from shift_manager.queue import privacy_journal
from shift_manager.queue.details import PrivateVisitReporter
from shift_manager.queue.field_policy import effective_hidden_fields
from shift_manager.queue.follow_up import reminder
from shift_manager.queue.models import QueueEntry, QueueEvent, ServiceCategory, VisitDetails
from shift_manager.queue.service import (
    QUEUE_CREATE_ROLES,
    QUEUE_READ_ROLES,
    QueueConflict,
    Role,
    _location,
    _owned_interaction,
    agent_is_busy,
    change_queue_disposition,
    enqueue,
    entries_for,
    start_service,
    transfer_recipients,
    transfer_service,
)


class QueueCommand(forms.Form):
    action = forms.ChoiceField(
        choices=[
            (value, value)
            for value in (
                "enqueue",
                "start",
                "immediate",
                "finish",
                "transfer",
                *QueueEvent.Action.values,
            )
        ]
    )
    entry = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    interaction = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    recipient = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    operation = forms.CharField(required=False, max_length=128)
    category = forms.CharField(required=False, max_length=19)
    customer_name = forms.CharField(
        required=False, max_length=VisitDetails._meta.get_field("customer_name").max_length
    )


@never_cache
@require_safe
@login_required
def locations(request):
    staff_grant = grants_for(request.user).filter(location=OuterRef("pk"), role=Role.LOCATION_ADMIN)
    stores = (
        locations_for(request.user, roles=QUEUE_READ_ROLES)
        .annotate(can_manage_staff=Exists(staff_grant))
        .select_related("organization")
        .order_by("organization__name", "name")
    )
    return render(
        request,
        "queue/locations.html",
        {
            "locations": stores,
            "coordination_organizations": coordination_organizations(request.user),
        },
    )


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
def location_queue(request, location_id):
    request.exception_reporter_filter = PrivateVisitReporter()
    captured_at = timezone.now()
    entries = entries_for(request.user, location_id, now=captured_at)
    locations = locations_for(request.user, roles=QUEUE_READ_ROLES)
    store = get_object_or_404(locations.select_related("organization"), pk=location_id)
    form = QueueCommand(request.POST if request.method == "POST" else None)
    status = 200
    problem = ""
    if request.method == "POST":
        if form.is_valid():
            try:
                active_visit = _run_command(request, store.pk, form.cleaned_data)
            except DatabaseError:
                status, problem = 503, gettext("The visit could not be saved. Try again.")
            except QueueConflict as error:
                status, problem = 409, str(error)
            except ValidationError:
                status, problem = 400, gettext("Check the ticket and category, then try again.")
            else:
                if active_visit is not None:
                    return redirect(
                        "close-visit-details", location_id, active_visit.entry_id, active_visit.pk
                    )
                path = reverse("location-queue", args=[location_id])
                return redirect(
                    f"{path}?view=absent" if request.GET.get("view") == "absent" else path
                )
        else:
            status, problem = 400, gettext("Check the ticket and category, then try again.")

    context = _queue_context(request, store, entries, captured_at=captured_at)
    context["problem"] = problem
    context["queue_diagnostics"] = settings.QUEUE_DIAGNOSTICS
    return render(request, "queue/location.html", context, status=status)


@never_cache
@require_safe
@login_required
def snapshot(request, location_id):
    captured_at = timezone.now()
    entries = entries_for(request.user, location_id, now=captured_at)
    store = get_object_or_404(locations_for(request.user, roles=QUEUE_READ_ROLES), pk=location_id)
    # Older pages may still be polling with the previous shell and no cancellation prompt.
    lifecycle_controls = request.GET.get("lifecycle") == "1"
    return render(
        request,
        "queue/snapshot.html",
        _queue_context(
            request,
            store,
            entries,
            captured_at=captured_at,
            lifecycle_controls=lifecycle_controls,
            transfer_controls=request.GET.get("transfer") == "1",
        ),
    )


def _queue_context(
    request, store, entries, *, captured_at, lifecycle_controls=True, transfer_controls=True
):
    active = entries.filter(
        Q(first_service_at__isnull=True) | Q(active_agent_id__isnull=False), inactive_reason=""
    )
    user = request.user
    roles = set(grants_for(user).filter(location=store).values_list("role", flat=True))
    can_serve = Role.AGENT in roles
    own = active.filter(active_agent_id=user.pk) if can_serve else active.none()
    board = (
        active.filter(Q(active_agent_id__isnull=True) | ~Q(active_agent_id=user.pk))
        if can_serve
        else active
    )
    show_absent = lifecycle_controls and request.GET.get("view") == "absent"
    if show_absent:
        board = entries.filter(inactive_reason=QueueEntry.InactiveReason.ABSENT)
    page = Paginator(board, 50).get_page(request.GET.get("page"))
    next_ticket = active.filter(first_service_at__isnull=True).first()
    counts = active.aggregate(
        waiting=Count("pk", filter=Q(first_service_at__isnull=True)),
        serving=Count("pk", filter=Q(active_agent_id__isnull=False)),
    )
    follow_up_reminder = None
    if can_serve:
        try:
            follow_up_reminder = reminder(request, store.pk)
        except DatabaseError:
            # A count timeout must leave the operational queue usable.
            pass
    can_create = not roles.isdisjoint(QUEUE_CREATE_ROLES)
    signer = _creation_signer(request, store.pk) if can_create else None
    return {
        "store": store,
        "reminder": follow_up_reminder,
        "page": page,
        "show_absent": show_absent,
        "lifecycle_controls": lifecycle_controls,
        "next_ticket": next_ticket,
        "own": own,
        "recipients": transfer_recipients(user, store) if transfer_controls and own else (),
        "captured_at": captured_at,
        "updated_at": captured_at.astimezone(ZoneInfo(store.timezone_name)),
        "counts": counts,
        "creation_operation": signer.sign(uuid4().hex) if signer else "",
        # Compare scopes across fragments without exposing the session key.
        "creation_scope": signer.signature("form-scope") if signer else "",
        "can_create": can_create,
        "can_manage_staff": Role.LOCATION_ADMIN in roles,
        "can_serve": can_serve,
        "can_start": can_serve and not agent_is_busy(user.pk),
        "show_category": "category" not in effective_hidden_fields(store.organization),
        "show_arrival_name": (
            can_create
            and "customer_name" not in effective_hidden_fields(store.organization)
            and privacy_journal.current()
        ),
        "categories": (
            ServiceCategory.objects.filter(
                organization_id=store.organization_id, active=True
            ).order_by("name", "pk")
            if can_create
            else ()
        ),
    }


def _creation_signer(request, location_id):
    return signing.TimestampSigner(
        salt=f"queue.create:{request.user.pk}:{location_id}:{request.session.session_key}"
    )


def _run_command(request, location_id, command):
    user = request.user
    action = command["action"]
    if command["customer_name"] and action not in ("enqueue", "immediate"):
        raise ValidationError("Invalid creation operation.")
    if action in ("enqueue", "immediate"):
        try:
            # A live session can outlast one cookie as other tabs renew activity.
            # The normal session and grant checks still apply to every submission.
            value = _creation_signer(request, location_id).unsign(
                command["operation"], max_age=MAX_AGENT_ABSOLUTE_MINUTES * 60
            )
            operation_id = UUID(value)
        except (signing.BadSignature, ValueError) as error:
            roles = QUEUE_CREATE_ROLES if action == "enqueue" else [Role.AGENT]
            _location(user, location_id, roles=roles)
            raise ValidationError("Invalid creation operation.") from error

    entry = command["entry"]
    category = command["category"]
    match action:
        case "enqueue":
            enqueue(
                user,
                location_id,
                category=category,
                operation_id=operation_id,
                customer_name=command["customer_name"],
            )
        case "start":
            return start_service(user, location_id, entry_id=entry)
        case "immediate":
            return start_service(
                user,
                location_id,
                immediate=True,
                entry_id=entry,
                category=category,
                operation_id=operation_id,
                customer_name=command["customer_name"],
            )
        case "finish":
            if entry is None:
                raise ValidationError("Select an active ticket.")
            # A stale queue form can reopen the scoped completion page, but cannot close a visit.
            store = _location(user, location_id, roles=[Role.AGENT])
            return _owned_interaction(user, store, entry, command["interaction"])
        case "transfer":
            if entry is None or command["interaction"] is None or command["recipient"] is None:
                raise ValidationError("Select an active ticket and recipient.")
            transfer_service(
                user,
                location_id,
                entry_id=entry,
                interaction_id=command["interaction"],
                recipient_id=command["recipient"],
            )
        case "absent" | "cancel" | "restore":
            if entry is None:
                raise ValidationError("Select a ticket.")
            change_queue_disposition(user, location_id, entry_id=entry, action=command["action"])
