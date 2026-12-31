"""Private aggregate calculation for an already authorized set of locations."""

from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.models import (
    Count,
    DateField,
    DateTimeField,
    Exists,
    F,
    Func,
    OuterRef,
    Q,
    Subquery,
    Value,
)
from django.db.models.functions import Cast, Coalesce
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST, require_safe

from shift_manager.accounts.models import LocationGrant, Organization, Territory, TerritoryEvent
from shift_manager.accounts.permissions import grants_for, locations_for
from shift_manager.queue.models import Interaction, QueueEntry
from shift_manager.queue.report_access import (
    ReportCodeForm,
    ReportVerificationRequired,
    coordination_locations,
    coordination_scope,
    issue_coordination_proof,
    report_scope,
    with_report_challenge,
)
from shift_manager.queue.reports import ReportFilters
from shift_manager.queue.service import _location


def _local_date(timestamp, zone):
    # PostgreSQL's timezone(text, timestamptz) returns local wall time. Cast that
    # value directly to a date so a clock change across midnight is respected.
    return Cast(
        Func(zone, timestamp, function="timezone", output_field=DateTimeField()), DateField()
    )


def _historical_closures(locations, start, end):
    """Classify already-authorized closures by event time, including unknown history."""
    scope = locations.filter(pk=OuterRef("entry__location_id"))
    moves = TerritoryEvent.objects.filter(
        organization_id=OuterRef("entry__location__organization_id"),
        location_id=OuterRef("entry__location_id"),
        action=TerritoryEvent.Action.MOVE,
        at__lte=OuterRef("ended_at"),
    ).order_by("-at", "-pk")
    return (
        Interaction.objects.filter(transferred=False)
        .alias(
            local_end=_local_date(F("ended_at"), F("entry__location__timezone_name")),
            authorized=Exists(
                scope.filter(Q(direct_location=F("pk")) | Q(visible_since__lt=OuterRef("ended_at")))
            ),
        )
        .filter(authorized=True, local_end__range=(start, end))
        .annotate(
            known=Exists(moves),
            territory=Subquery(moves.values("territory_id")[:1]),
            territory_name=Subquery(moves.values("territory__name")[:1]),
        )
        .values("entry__location_id", "known", "territory", "territory_name")
        .annotate(closed=Count("pk"))
        .order_by("entry__location_id", "territory_name", "territory")
    )


def _location_summary(locations, start, end, now, *, derived=False, include_closed=True):
    """Return aggregate rows for a pre-authorized, single-organization queryset.

    This calculation does not establish authorization or validate report access.
    ``now`` must be an aware instant; the range consists of inclusive local dates.
    """
    interactions = Interaction.objects.filter(entry_id=OuterRef("pk"))
    waiting = (
        QueueEntry.objects.filter(location_id=OuterRef("pk"), inactive_reason="")
        .alias(
            has_interaction=Exists(interactions),
            arrival_day=_local_date(F("arrived_at"), F("location__timezone_name")),
            today=_local_date(
                Value(now, output_field=DateTimeField()), F("location__timezone_name")
            ),
        )
        .filter(has_interaction=False, arrival_day=F("today"))
        .order_by()
        .values("location_id")
        .annotate(total=Count("pk"))
        .values("total")
    )
    active = (
        Interaction.objects.filter(entry__location_id=OuterRef("pk"), ended_at__isnull=True)
        .order_by()
        .values("entry__location_id")
        .annotate(total=Count("pk"))
        .values("total")
    )
    closed = (
        Interaction.objects.filter(entry__location_id=OuterRef("pk"), transferred=False)
        .alias(local_end=_local_date(F("ended_at"), F("entry__location__timezone_name")))
        .filter(local_end__range=(start, end))
        .order_by()
        .values("entry__location_id")
        .annotate(total=Count("pk"))
        .values("total")
    )
    if derived:
        # Keep operational state out of a derived scope. Compare completed facts
        # against both authority boundaries before aggregating, not after.
        closed = closed.filter(
            Q(ended_at__gt=OuterRef("visible_since"))
            | Q(entry__location_id=OuterRef("direct_location"))
        )
        waiting = waiting.filter(location_id=OuterRef("direct_location"))
        active = active.filter(entry__location_id=OuterRef("direct_location"))
    fields = ("pk", "name", "direct") if derived else ("pk", "name")
    rows = (
        locations.order_by()
        .values(*fields)
        .annotate(waiting=Coalesce(Subquery(waiting), 0), active=Coalesce(Subquery(active), 0))
    )
    if include_closed:
        return rows.annotate(closed=Coalesce(Subquery(closed), 0))
    return rows


@transaction.atomic
def _direct_scope(request, location_id):
    role = LocationGrant.Role.COORDINATOR
    store = _location(request.user, location_id, roles=[role], lock=True)
    identity = report_scope(request, location_id)
    grants = grants_for(request.user).filter(
        role=role, location__organization_id=store.organization_id
    )
    locations = tuple(
        grants.order_by("location_id").values_list(
            "pk", "location_id", "location__timezone_name", "location__name"
        )
    )
    if not any(row[1] == location_id for row in locations):
        raise PermissionDenied
    return identity, locations


class CoordinationFilters(ReportFilters):
    own = None
    store_name = forms.CharField(label=_("Search stores"), required=False, max_length=120)


@never_cache
@require_safe
@login_required
@with_report_challenge
def coordination(request, location_id):
    """Offer only direct coordinator totals from one authorized organization."""
    store = _location(request.user, location_id, roles=[LocationGrant.Role.COORDINATOR])
    initial = _direct_scope(request, location_id)
    now = timezone.now()
    today = now.astimezone(ZoneInfo(store.timezone_name)).date()
    form = CoordinationFilters(request.GET or None, initial={"day": today.isoformat()})
    context = {"store": store, "form": form}
    status = 400 if form.is_bound and not form.is_valid() else 200
    if status == 200:
        filters = form.cleaned_data if form.is_bound else {}
        start = filters.get("day") or today
        end = filters.get("end_day") or start
        locations = locations_for(request.user, roles=[LocationGrant.Role.COORDINATOR]).filter(
            pk__in=[row[1] for row in initial[1]],
            organization_id=store.organization_id,
        )
        if name := filters.get("store_name"):
            locations = locations.filter(name__icontains=name)
        context.update(
            day=start,
            end_day=end,
            rows=list(_location_summary(locations, start, end, now).order_by("name", "pk")),
        )
    response = render(request, "queue/coordination.html", context, status=status)
    if _direct_scope(request, location_id) != initial:
        raise PermissionDenied
    return response


def _challenge(request, organization_id, form, *, status):
    return render(
        request,
        "queue/report_verification.html",
        {
            "organization_id": organization_id,
            "form": form,
        },
        status=status,
    )


@never_cache
@require_POST
@login_required
@sensitive_post_parameters()
def verify_coordination(request, organization_id):
    form = ReportCodeForm(request.POST)
    if form.is_valid():
        try:
            if issue_coordination_proof(request, organization_id, form.cleaned_data["code"]):
                return redirect("territory-coordination", organization_id=organization_id)
        except ReportVerificationRequired as error:
            raise PermissionDenied from error
        form.add_error(None, _("The code could not be verified."))
    else:
        try:
            coordination_scope(request, organization_id)
        except ReportVerificationRequired:
            pass
    return _challenge(request, organization_id, form, status=400)


@never_cache
@require_safe
@login_required
def territory_coordination(request, organization_id):
    try:
        initial = coordination_scope(request, organization_id)
    except ReportVerificationRequired as error:
        return _challenge(
            request, organization_id, ReportCodeForm() if error.enrolled else None, status=403
        )
    organization = Organization.objects.get(pk=organization_id)
    locations = coordination_locations(request.user, organization).filter(
        pk__in=[row[0] for row in initial[1]]
    )
    territories = Territory.objects.filter(
        organization=organization, pk__in=locations.filter(territorial=True).values("territory_id")
    ).order_by("name")
    now = timezone.now()
    today = now.astimezone(ZoneInfo(initial[1][0][2])).date()
    form = CoordinationFilters(request.GET or None, initial={"day": today.isoformat()})
    form.fields["territory"] = forms.ModelChoiceField(
        queryset=territories, required=False, label=_("Territory")
    )
    context = {"organization": organization, "form": form}
    status = 400 if form.is_bound and not form.is_valid() else 200
    if status == 200:
        filters = form.cleaned_data if form.is_bound else {}
        start = filters.get("day") or today
        end = filters.get("end_day") or start
        if name := filters.get("store_name"):
            locations = locations.filter(name__icontains=name)
        if territory := filters.get("territory"):
            # Restrict to the currently proven interval even for an overlapping direct grant.
            locations = locations.filter(territory=territory, territorial=True).annotate(
                direct_location=Value(None, output_field=locations.model._meta.pk),
                direct=Value(False),
            )
        # A concurrent closure must not appear as both in service and completed.
        # Keep the live authorization recheck outside this read snapshot.
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            rows = list(
                _location_summary(
                    locations, start, end, now, derived=True, include_closed=False
                ).order_by("name", "pk")
            )
            groups = list(_historical_closures(locations, start, end))
        by_store = {row["pk"]: row for row in rows}
        for row in rows:
            row.update(closed=0, history=[])
        for group in groups:
            row = by_store[group["entry__location_id"]]
            row["history"].append(group)
            row["closed"] += group["closed"]
        context.update(
            day=start, end_day=end, rows=rows, closed_total=sum(row["closed"] for row in rows)
        )
    response = render(request, "queue/coordination.html", context, status=status)
    if coordination_scope(request, organization_id) != initial:
        raise PermissionDenied
    return response
