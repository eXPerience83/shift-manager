"""Private aggregate calculation for an already authorized set of locations."""

from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import (
    Case,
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
    When,
)
from django.db.models.functions import Cast, Coalesce, Greatest
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from shift_manager.accounts.models import Location, LocationGrant, TerritoryEvent, TerritoryGrant
from shift_manager.accounts.permissions import grants_for, locations_for
from shift_manager.queue.models import Interaction, QueueEntry
from shift_manager.queue.report_access import report_scope, with_report_challenge
from shift_manager.queue.reports import ReportFilters
from shift_manager.queue.service import _location


def _local_date(timestamp, zone):
    # PostgreSQL's timezone(text, timestamptz) returns local wall time. Cast that
    # value directly to a date so a clock change across midnight is respected.
    return Cast(
        Func(zone, timestamp, function="timezone", output_field=DateTimeField()), DateField()
    )


def _location_summary(locations, start, end, now, *, derived=False):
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
    return (
        locations.order_by()
        .values("pk", "name")
        .annotate(
            waiting=Coalesce(Subquery(waiting), 0),
            active=Coalesce(Subquery(active), 0),
            closed=Coalesce(Subquery(closed), 0),
        )
    )


def _coordination_locations(user, organization):
    """Union of current coordinator grants for one organization, never general store access."""
    direct = grants_for(user).filter(
        location_id=OuterRef("pk"), role=LocationGrant.Role.COORDINATOR
    )
    if not user.is_authenticated or not user.is_active:
        return Location.objects.none()
    territorial = TerritoryGrant.objects.filter(
        user=user,
        user__assignment_revision=user.assignment_revision,
        organization=organization,
        territory_id=OuterRef("territory_id"),
    )
    events = TerritoryEvent.objects.filter(organization=organization).order_by("-pk")
    moves = events.filter(action=TerritoryEvent.Action.MOVE, location_id=OuterRef("pk"))
    grants = events.filter(
        subject=user,
        territory_id=OuterRef("territory_id"),
        action__in=(TerritoryEvent.Action.GRANT, TerritoryEvent.Action.REVOKE),
    )
    return (
        Location.objects.filter(organization=organization)
        .annotate(
            direct=Exists(direct),
            territorial=Exists(territorial),
            last_move=Subquery(moves.values("at")[:1]),
            last_territory=Subquery(moves.values("territory_id")[:1]),
            last_grant=Subquery(grants.values("at")[:1]),
            last_action=Subquery(grants.values("action")[:1]),
        )
        .filter(
            Q(direct=True)
            | Q(
                territorial=True,
                last_territory=F("territory_id"),
                last_action=TerritoryEvent.Action.GRANT,
                last_move__isnull=False,
                last_grant__isnull=False,
            )
        )
        .annotate(
            visible_since=Greatest("last_move", "last_grant"),
            direct_location=Case(When(direct=True, then=F("pk"))),
        )
    )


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
