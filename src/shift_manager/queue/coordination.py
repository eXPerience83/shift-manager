"""Private aggregate calculation for an already authorized set of locations."""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import (
    Count,
    DateField,
    DateTimeField,
    Exists,
    F,
    Func,
    OuterRef,
    Subquery,
    Value,
)
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone

from shift_manager.accounts.models import LocationGrant
from shift_manager.accounts.permissions import grants_for, locations_for
from shift_manager.queue.models import Interaction, QueueEntry
from shift_manager.queue.report_access import report_scope
from shift_manager.queue.service import _location


def _local_date(timestamp, zone):
    # PostgreSQL's timezone(text, timestamptz) returns local wall time. Cast that
    # value directly to a date so a clock change across midnight is respected.
    return Cast(
        Func(zone, timestamp, function="timezone", output_field=DateTimeField()), DateField()
    )


def _location_summary(locations, start, end, now):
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
    return (
        locations.order_by()
        .values("pk", "name")
        .annotate(
            waiting=Coalesce(Subquery(waiting), 0),
            active=Coalesce(Subquery(active), 0),
            closed=Coalesce(Subquery(closed), 0),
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


def direct_summary(request, location_id, start, end):
    """Check the coordinator's current direct scope before and after the aggregate query."""
    if not 0 <= (end - start).days < 31:
        raise PermissionDenied
    initial = _direct_scope(request, location_id)
    stores = locations_for(request.user, roles=[LocationGrant.Role.COORDINATOR]).filter(
        pk__in=[row[1] for row in initial[1]]
    )
    rows = list(_location_summary(stores, start, end, timezone.now()).order_by("name", "pk"))
    if _direct_scope(request, location_id) != initial:
        raise PermissionDenied
    return rows
