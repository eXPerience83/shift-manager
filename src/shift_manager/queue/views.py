"""Render authorized location queues and delegate transitions to the queue service."""

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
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
        choices=[("", "No category"), *QueueEntry.Category.choices],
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
                status, problem = 400, "Check the ticket and category, then try again."
            else:
                return redirect("location-queue", location_id=location_id)
        else:
            status, problem = 400, "Check the ticket and category, then try again."

    active = entries.filter(Q(interaction__isnull=True) | Q(interaction__completed_at__isnull=True))
    page = Paginator(active, 50).get_page(request.GET.get("page"))
    user = request.user
    return render(
        request,
        "queue/location.html",
        {
            "store": store,
            "page": page,
            "waiting": active.filter(interaction__isnull=True).exists(),
            "can_create": locations_for(user, roles=QUEUE_CREATE_ROLES)
            .filter(pk=store.pk)
            .exists(),
            "can_manage_staff": locations_for(user, roles=[Role.LOCATION_ADMIN])
            .filter(pk=store.pk)
            .exists(),
            "can_serve": locations_for(user, roles=[Role.AGENT]).filter(pk=store.pk).exists(),
            "categories": QueueEntry.Category.choices,
            "problem": problem,
        },
        status=status,
    )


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
