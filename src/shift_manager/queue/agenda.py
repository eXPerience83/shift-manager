"""Weekly personal follow-ups and a count-only agenda for store administrators."""

from datetime import date
from zoneinfo import ZoneInfo

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.db.models import Count
from django.http import Http404, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from shift_manager.accounts.models import LocationGrant
from shift_manager.accounts.permissions import locations_for
from shift_manager.accounts.staff import eligible_follow_up_grants
from shift_manager.queue import privacy_journal
from shift_manager.queue.details import PrivateVisitReporter
from shift_manager.queue.field_policy import effective_hidden_fields, require_current_visit_policy
from shift_manager.queue.follow_up import (
    CONTACT_DATE,
    pending_interventions,
    pending_tasks,
    task_creation_allowed,
    unassigned_follow_up_ids,
    unassigned_tasks,
)
from shift_manager.queue.models import Interaction
from shift_manager.queue.search import filter_tasks, filter_visits
from shift_manager.queue.service import Role, _location


@never_cache
@require_http_methods(["GET", "HEAD"])
@login_required
@transaction.atomic
def unassigned_follow_ups(request, location_id):
    """Show only store-local ticket references to the authorized manager."""
    roles = [Role.LOCATION_ADMIN]
    store = _location(request.user, location_id, roles=roles, lock=True)
    organization = store.organization
    if "follow_up" in effective_hidden_fields(organization):
        raise Http404
    if not privacy_journal.current():
        return HttpResponse(_("Visit details are temporarily unavailable."), status=503)

    now = timezone.now()
    tasks = unassigned_follow_up_ids(store, organization, now)
    numbers = tasks.order_by("entry__number", "pk").values_list("entry__number", flat=True)
    page = Paginator(numbers, 25).get_page(request.GET.get("page"))
    independent = (
        unassigned_tasks(store, organization, now).order_by("pk").values_list("pk", flat=True)
    )
    task_page = Paginator(independent, 25).get_page(request.GET.get("task_page"))
    recipients = eligible_follow_up_grants(request.user, store) if page or task_page else ()
    response = render(
        request,
        "queue/unassigned_follow_ups.html",
        {"store": store, "page": page, "task_page": task_page, "recipients": recipients},
    )
    require_current_visit_policy(organization)
    if not privacy_journal.current():
        return HttpResponse(_("Visit details are temporarily unavailable."), status=503)
    if not locations_for(request.user, roles=roles).filter(pk=store.pk).exists():
        raise PermissionDenied
    return response


def _selected_day(raw, today):
    if not raw:
        return today
    try:
        day = parse_date(raw) if len(raw) == 10 else None
    except ValueError as error:
        raise Http404 from error
    if day is None or day.isoformat() != raw:
        raise Http404
    return day


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
def weekly_agenda(request, location_id, *, team=False):
    if team and request.method == "POST":
        return HttpResponseNotAllowed(["GET", "HEAD"])
    request.exception_reporter_filter = PrivateVisitReporter()
    try:
        return _weekly_agenda(request, location_id, team)
    except DatabaseError:
        return HttpResponse(_("Visit details are temporarily unavailable."), status=503)


@transaction.atomic
def _weekly_agenda(request, location_id, team):
    role = Role.LOCATION_ADMIN if team else Role.AGENT
    store = _location(request.user, location_id, roles=[role], lock=True)
    organization = store.organization
    hidden = effective_hidden_fields(organization)
    if {"follow_up", "next_contact"}.intersection(hidden):
        raise Http404
    if not privacy_journal.current():
        return HttpResponse(_("Visit details are temporarily unavailable."), status=503)

    now = timezone.now()
    today = now.astimezone(ZoneInfo(store.timezone_name)).date()
    # A date picker on filtered results submits the date with the search term.
    day = _selected_day(request.GET.get("day", request.POST.get("day")), today)
    monday = day.toordinal() - day.weekday()
    last = min(monday + 6, date.max.toordinal())
    days = [date.fromordinal(ordinal) for ordinal in range(monday, last + 1)]
    raw_agent = request.GET.get("agent", "") if team else ""
    filter_agent = None
    roster = {}
    interventions = Interaction.objects.all()
    if team:
        roster = {
            str(agent_id): username
            for agent_id, username in LocationGrant.objects.filter(
                location=store, role=Role.AGENT, user__is_active=True
            )
            .order_by("user__username", "user_id")
            .values_list("user_id", "user__username")
        }
        if raw_agent:
            if raw_agent not in roster:
                raise Http404
            filter_agent = int(raw_agent)
    else:
        filter_agent = request.user.pk
    if filter_agent is not None:
        interventions = interventions.filter(entry__details__follow_up_grant__user_id=filter_agent)
    pending = pending_interventions(interventions, store, organization, now)
    searching = request.method == "POST"
    search = None
    if not team:
        pending, search = filter_visits(request, pending, hidden, tasks=True)
    independent = pending_tasks(store, organization, now, user=None if team else request.user)
    if team and filter_agent is not None:
        independent = independent.filter(assignee__user_id=filter_agent)
    independent = filter_tasks(independent, search, hidden)
    task_week = independent.filter(details__next_contact__range=(days[0], days[-1]))
    task_day = task_week.filter(details__next_contact=day)
    week = pending.filter(**{f"{CONTACT_DATE}__range": (days[0], days[-1])})
    counts = dict(week.values_list(CONTACT_DATE).annotate(total=Count("pk")))
    for item, number in task_week.values_list("details__next_contact").annotate(total=Count("pk")):
        counts[item] = counts.get(item, 0) + number
    selected = week.filter(**{CONTACT_DATE: day})
    route = "store-follow-up-agenda" if team else "my-follow-up-agenda"
    base_url = reverse(route, args=[store.pk])

    def day_url(ordinal):
        if not 1 <= ordinal <= date.max.toordinal():
            return None
        query = {"day": date.fromordinal(ordinal).isoformat()}
        if raw_agent:
            query["agent"] = raw_agent
        return reverse(route, args=[store.pk], query=query)

    context = {
        "store": store,
        "team": team,
        "base_url": base_url,
        "day": day,
        "days": [(item, counts.get(item, 0), day_url(item.toordinal())) for item in days],
        "total": sum(counts.values()),
        "day_total": counts.get(day, 0),
        "previous": day_url(day.toordinal() - 7),
        "today": day_url(today.toordinal()),
        "next": day_url(day.toordinal() + 7),
    }
    if team:
        by_agent = dict(
            selected.values_list("entry__details__follow_up_grant__user_id").annotate(
                total=Count("pk")
            )
        )
        for key, number in task_day.values_list("assignee__user_id").annotate(total=Count("pk")):
            by_agent[key] = by_agent.get(key, 0) + number
        context.update(
            agents=roster.items(),
            selected_agent=raw_agent,
            agent_counts=[
                (name, by_agent.get(int(key), 0))
                for key, name in roster.items()
                if not raw_agent or raw_agent == key
            ],
        )
    else:
        results = selected.order_by("entry__number", "pk").values_list(
            "pk", "entry__number", "agent_id"
        )
        page = (request.POST if searching else request.GET).get("page")
        context.update(
            can_create_task=task_creation_allowed(organization),
            contacts=Paginator(results, 25).get_page(page),
            task_page=Paginator(
                task_day.order_by("details__contact_time", "pk").values_list(
                    "pk", "details__contact_time"
                ),
                25,
            ).get_page((request.POST if searching else request.GET).get("task_page")),
            list_url=day_url(day.toordinal()),
            searching=searching,
            search=search,
        )
    response = render(
        request,
        "queue/agenda.html",
        context,
        status=400 if searching and not search.is_valid() else 200,
    )
    require_current_visit_policy(organization)
    return response
