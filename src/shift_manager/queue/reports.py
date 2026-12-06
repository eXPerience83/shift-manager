"""Daily operational counts scoped to a store and the viewer's grants."""

from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Avg, Count, F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce, TruncDate
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from shift_manager.accounts.models import LocationGrant
from shift_manager.accounts.permissions import grants_for
from shift_manager.queue.models import Interaction, QueueEntry, QueueEvent
from shift_manager.queue.service import QUEUE_READ_ROLES, _location


class ReportFilters(forms.Form):
    day = forms.DateField(
        label=_("Report date"), required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    own = forms.BooleanField(label=_("Only my interventions"), required=False)


def store_report(interventions):
    closed = interventions.filter(transferred=False)
    first_started = Interaction.objects.filter(entry_id=OuterRef("pk")).order_by("started_at", "pk")
    first_absence = QueueEvent.objects.filter(
        entry_id=OuterRef("pk"), action=QueueEvent.Action.ABSENT
    ).order_by("at", "pk")
    visits = QueueEntry.objects.filter(pk__in=closed.values("entry_id")).annotate(
        first_service=Subquery(first_started.values("started_at")[:1]),
        first_absent=Subquery(first_absence.values("at")[:1]),
    )
    return visits.aggregate(
        completed=Count("pk"),
        initial_wait=Avg(Coalesce("first_absent", "first_service") - F("arrived_at")),
        rejoin_wait=Avg(F("first_service") - F("rejoined_at"), filter=Q(rejoined_at__isnull=False)),
    )


def local_day_interventions(interventions, day, zone):
    # A clock change can move back across local midnight.
    return interventions.alias(local_end_date=TruncDate("ended_at", tzinfo=zone)).filter(
        local_end_date=day
    )


@never_cache
@require_safe
@login_required
def daily_report(request, location_id):
    role = LocationGrant.Role
    store = _location(request.user, location_id, roles=QUEUE_READ_ROLES)
    roles = set(grants_for(request.user).filter(location=store).values_list("role", flat=True))
    if not roles:
        raise PermissionDenied
    can_compare = bool(roles.intersection({role.LOCATION_ADMIN, role.COORDINATOR}))
    can_serve = role.AGENT in roles
    zone = ZoneInfo(store.timezone_name)
    today = timezone.localdate(timezone=zone)
    form = ReportFilters(request.GET or None, initial={"day": today.isoformat()})
    if not (can_compare and can_serve):
        form.fields.pop("own")
    context = {"form": form, "store": store}
    if form.is_bound and not form.is_valid():
        return render(request, "queue/daily_report.html", context, status=400)
    filters = form.cleaned_data if form.is_bound else {}
    day = filters.get("day") or today
    own = not can_compare or filters.get("own", False)
    interventions = local_day_interventions(
        Interaction.objects.filter(entry__location=store), day, zone
    )
    if own:
        interventions = interventions.filter(agent=request.user)
    context.update(
        day=day,
        own=own,
        timings=interventions.aggregate(
            count=Count("pk"), duration=Avg(F("ended_at") - F("started_at"))
        ),
        visits=None if own else store_report(interventions),
    )
    return render(request, "queue/daily_report.html", context)
