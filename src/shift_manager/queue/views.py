"""Render authorized location queues and delegate transitions to the queue service."""

from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from shift_manager.accounts.permissions import locations_for
from shift_manager.queue.models import QueueEntry
from shift_manager.queue.service import (
    QUEUE_CREATE_ROLES,
    QUEUE_READ_ROLES,
    QueueConflict,
    Role,
    complete_service,
    enqueue,
    entries_for,
    start_service,
)


class QueueCommand(forms.Form):
    action = forms.ChoiceField(
        choices=[(value, value) for value in ("enqueue", "start", "immediate", "finish")]
    )
    entry = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    category = forms.ChoiceField(
        required=False,
        choices=[("", gettext_lazy("No category")), *QueueEntry.Category.choices],
    )


@never_cache
@require_safe
@login_required
def locations(request):
    stores = locations_for(request.user, roles=QUEUE_READ_ROLES).order_by(
        "organization__name", "name"
    )
    return render(
        request, "queue/locations.html", {"locations": stores.select_related("organization")}
    )


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
def location_queue(request, location_id):
    entries = entries_for(request.user, location_id)
    locations = locations_for(request.user, roles=QUEUE_READ_ROLES)
    store = get_object_or_404(locations.select_related("organization"), pk=location_id)
    form = QueueCommand(request.POST if request.method == "POST" else None)
    status = 200
    problem = ""
    if request.method == "POST":
        if form.is_valid():
            try:
                _run_command(request.user, store.pk, form.cleaned_data)
            except QueueConflict as error:
                status, problem = 409, str(error)
            except ValidationError:
                status, problem = 400, gettext("Check the ticket and category, then try again.")
            else:
                return redirect("location-queue", location_id=location_id)
        else:
            status, problem = 400, gettext("Check the ticket and category, then try again.")

    context = _queue_context(request, store, entries)
    context["can_manage_staff"] = (
        locations_for(request.user, roles=[Role.LOCATION_ADMIN]).filter(pk=store.pk).exists()
    )
    context["problem"] = problem
    return render(request, "queue/location.html", context, status=status)


@never_cache
@require_safe
@login_required
def snapshot(request, location_id):
    entries = entries_for(request.user, location_id)
    store = get_object_or_404(locations_for(request.user, roles=QUEUE_READ_ROLES), pk=location_id)
    return render(request, "queue/snapshot.html", _queue_context(request, store, entries))


def _queue_context(request, store, entries):
    active = entries.filter(Q(interaction__isnull=True) | Q(interaction__completed_at__isnull=True))
    user = request.user
    can_serve = locations_for(user, roles=[Role.AGENT]).filter(pk=store.pk).exists()
    own = active.filter(interaction__agent=user) if can_serve else active.none()
    board = active.exclude(interaction__agent=user) if can_serve else active
    page = Paginator(board, 50).get_page(request.GET.get("page"))
    next_ticket = active.filter(interaction__isnull=True).first()
    counts = active.aggregate(
        waiting=Count("pk", filter=Q(interaction__isnull=True)),
        serving=Count("pk", filter=Q(interaction__isnull=False)),
    )
    captured_at = timezone.now()
    return {
        "store": store,
        "page": page,
        "next_ticket": next_ticket,
        "own": own,
        "captured_at": captured_at,
        "updated_at": captured_at.astimezone(ZoneInfo(store.timezone_name)),
        "counts": counts,
        "can_create": can_serve
        or locations_for(user, roles=QUEUE_CREATE_ROLES).filter(pk=store.pk).exists(),
        "can_serve": can_serve,
        "categories": QueueEntry.Category.choices,
    }


def _run_command(user, location_id, command):
    entry = command["entry"]
    category = command["category"]
    match command["action"]:
        case "enqueue":
            enqueue(user, location_id, category=category)
        case "start":
            start_service(user, location_id, entry_id=entry)
        case "immediate":
            start_service(user, location_id, immediate=True, entry_id=entry, category=category)
        case "finish":
            if entry is None:
                raise ValidationError("Select an active ticket.")
            complete_service(user, location_id, entry_id=entry)
