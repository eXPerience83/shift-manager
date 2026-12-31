"""Operational counts scoped to a store and the viewer's grants."""

from datetime import date
from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.models import Avg, Count, F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce, TruncDate
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from shift_manager.accounts.models import LocationGrant
from shift_manager.accounts.permissions import grants_for
from shift_manager.queue.models import Interaction, QueueEntry, QueueEvent
from shift_manager.queue.report_access import (
    report_scope,
    require_same_report_scope,
    with_report_challenge,
)
from shift_manager.queue.service import QUEUE_READ_ROLES, _location


class ReportFilters(forms.Form):
    day = forms.DateField(
        label=_("Report date"), required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    end_day = forms.DateField(
        label=_("End date (optional)"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    own = forms.BooleanField(label=_("Only my interventions"), required=False)

    def clean(self):
        filters = super().clean()
        start, end = filters.get("day"), filters.get("end_day")
        if end and not start and "day" not in self.errors:
            self.add_error("day", _("Choose a start date for the range."))
        elif start and end and not 0 <= (end - start).days < 31:
            self.add_error("end_day", _("Choose a range of up to 31 days in date order."))
        return filters


def store_report(interventions):
    closed = interventions.filter(transferred=False)
    first_started = Interaction.objects.filter(entry_id=OuterRef("pk")).order_by("started_at", "pk")
    first_absence = QueueEvent.objects.filter(
        entry_id=OuterRef("pk"), action=QueueEvent.Action.ABSENT
    ).order_by("at", "pk")
    visits = QueueEntry.objects.filter(pk__in=closed.values("entry_id")).annotate(
        first_service=Subquery(first_started.values("started_at")[:1]),
        first_origin=Subquery(first_started.order_by("pk").values("origin")[:1]),
        first_absent=Subquery(first_absence.values("at")[:1]),
    )
    # An immediate start is a service, not a queued wait of zero seconds.
    queued = ~Q(
        first_origin__in=(Interaction.Origin.WALK_IN_EMPTY, Interaction.Origin.WALK_IN_WAITING)
    )
    return visits.aggregate(
        completed=Count("pk"),
        walk_ins_with_wait=Count("pk", filter=Q(first_origin=Interaction.Origin.WALK_IN_WAITING)),
        initial_wait=Avg(
            Coalesce("first_absent", "first_service") - F("arrived_at"), filter=queued
        ),
        rejoin_wait=Avg(F("first_service") - F("rejoined_at"), filter=Q(rejoined_at__isnull=False)),
    )


def local_day_interventions(interventions, day, zone):
    return local_period_interventions(interventions, day, day, zone)


def local_period_interventions(interventions, start, end, zone):
    # A clock change can move back across local midnight.
    return interventions.alias(local_end_date=TruncDate("ended_at", tzinfo=zone)).filter(
        local_end_date__range=(start, end)
    )


def daily_activity(interventions, start, end, *, own):
    daily = (
        interventions.annotate(local_end_date=F("local_end_date"))
        .values("local_end_date")
        .annotate(
            interventions=Count("pk"),
            transfers=Count("pk", filter=Q(transferred=True)),
            closures=Count("pk", filter=Q(transferred=False)),
        )
    )
    if not own:
        daily = daily.annotate(visits=Count("entry_id", filter=Q(transferred=False), distinct=True))
    by_day = {row["local_end_date"]: row for row in daily}
    return [
        (day, by_day.get(day, {"interventions": 0, "visits": 0, "transfers": 0, "closures": 0}))
        for day in (
            date.fromordinal(ordinal) for ordinal in range(start.toordinal(), end.toordinal() + 1)
        )
    ]


def _report_roles(user, store):
    return set(grants_for(user).filter(location=store).values_list("role", flat=True))


@never_cache
@require_safe
@login_required
@with_report_challenge
def daily_report(request, location_id):
    role = LocationGrant.Role
    store = _location(request.user, location_id, roles=QUEUE_READ_ROLES)
    initial = report_scope(request, store.pk)
    roles = _report_roles(request.user, store)
    if not roles:
        raise PermissionDenied
    can_compare = bool(roles.intersection({role.LOCATION_ADMIN, role.COORDINATOR}))
    can_serve = role.AGENT in roles
    zone = ZoneInfo(store.timezone_name)
    today = timezone.localdate(timezone=zone)
    form = ReportFilters(request.GET or None, initial={"day": today.isoformat()})
    if not (can_compare and can_serve):
        form.fields.pop("own")
    context = {
        "form": form,
        "store": store,
        "can_serve": can_serve,
        "can_coordinate": role.COORDINATOR in roles,
        "report_url": reverse("daily-report", args=[store.pk]),
    }
    if form.is_bound and not form.is_valid():
        response = render(request, "queue/daily_report.html", context, status=400)
        require_same_report_scope(request, store.pk, initial)
        return response
    filters = form.cleaned_data if form.is_bound else {}
    day = filters.get("day") or today
    end = filters.get("end_day") or day
    own = not can_compare or filters.get("own", False)
    interventions = local_period_interventions(
        Interaction.objects.filter(entry__location=store), day, end, zone
    )
    if own:
        interventions = interventions.filter(agent=request.user)
    with transaction.atomic():
        # Keep daily rows and interval totals on the same PostgreSQL snapshot.
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        context.update(
            day=day,
            end_day=end,
            own=own,
            daily=daily_activity(interventions, day, end, own=own) if end > day else [],
            timings=interventions.aggregate(
                count=Count("pk"),
                transfers=Count("pk", filter=Q(transferred=True)),
                closures=Count("pk", filter=Q(transferred=False)),
                duration=Avg(F("ended_at") - F("started_at")),
            ),
            visits=None if own else store_report(interventions),
        )
    response = render(request, "queue/daily_report.html", context)
    # Check live grants outside the read snapshot before returning calculated totals.
    require_same_report_scope(request, store.pk, initial)
    return response
