"""Eligibility for ordinary visit details and pending follow-ups."""

from calendar import monthrange
from datetime import date
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.db.models.functions import Collate, TruncDate
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from shift_manager.accounts.models import LocationGrant
from shift_manager.accounts.permissions import grants_for
from shift_manager.queue import privacy_journal
from shift_manager.queue.field_policy import effective_hidden_fields
from shift_manager.queue.identifiers import FOREIGN_DOCUMENT_TYPES, visible_document_types
from shift_manager.queue.models import Interaction, StandaloneTask, VisitDetails
from shift_manager.queue.service import Role, _location

CONTACT_DATE = "entry__details__next_contact"
DISMISSAL = "follow_up_dismissal"

PENDING_PERIODS = ("today", "overdue", "upcoming", "unscheduled")


def visit_return(store, hidden, params):
    """Build a same-store destination from presentation state only."""
    origin = params.get("origin")
    query = {}
    route = "my-visits"
    if origin == "agenda" and not {"follow_up", "next_contact"}.intersection(hidden):
        raw_day = params.get("day", "")
        try:
            day = parse_date(raw_day) if len(raw_day) == 10 else None
        except ValueError:
            day = None
        if day and day.isoformat() == raw_day:
            route = "my-follow-up-agenda"
            query["day"] = raw_day
        else:
            origin = None
    elif origin == "pending" and "follow_up" not in hidden:
        query["pending"] = "1"
        if params.get("review") == "1":
            query["review"] = "1"
        period = params.get("period")
        if period in PENDING_PERIODS and "next_contact" not in hidden:
            query["period"] = period
    elif origin != "history":
        origin = None
    page = params.get("page", "")
    if origin and page.isascii() and page.isdecimal() and len(page) <= 9:
        query["page"] = page
    return origin, reverse(route, args=[store.pk], query=query)


# Keep syntax-based eligibility for already saved tasks. New values also pass
# the stricter form validation before they can be stored.
PHONE_PATTERN = r"^\+?(?:[ ().-]*[0-9]){7,15}[ ()]*$"
DOCUMENT_PATTERNS = {
    VisitDetails.DocumentType.DNI: r"^[0-9]{8}[A-Za-z]$",
    VisitDetails.DocumentType.NIE: r"^([XxYyZz][0-9]{7}|[Xx][0-9]{8})[A-Za-z]$",
    VisitDetails.DocumentType.CIF: r"^[A-Za-z][0-9]{7}[0-9A-Za-z]$",
}
FOREIGN_DOCUMENT_PATTERN = r"^[[:alnum:]][[:alnum:] ./’'-]{0,38}[[:alnum:]]$"
NOTE_PATTERN = r"[[:alnum:]]"


def document_patterns(hidden):
    allowed = visible_document_types(hidden)
    return {kind: pattern for kind, pattern in DOCUMENT_PATTERNS.items() if kind in allowed}


def has_action_note(data, hidden):
    if "notes" in hidden or not data.get("notes"):
        return False
    # Match the stored-note predicate using the same PostgreSQL Unicode rules,
    # rather than relying on Python and the database locale agreeing on \w.
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT CAST(%s AS text) COLLATE "pg_unicode_fast" ~ %s',
            [data["notes"], NOTE_PATTERN],
        )
        return bool(cursor.fetchone()[0])


def identifier_filter(hidden, *, prefix="entry__details__"):
    result = Q(pk__in=[])
    if "phone" not in hidden:
        phone = f"{prefix}phone__regex"
        result |= Q(**{phone: PHONE_PATTERN}) & Q(**{phone: r"[1-9]"})
    for kind, pattern in document_patterns(hidden).items():
        document = Q(**{f"{prefix}document_type": kind, f"{prefix}document_number__regex": pattern})
        if kind == VisitDetails.DocumentType.CIF:
            document &= Q(**{f"{prefix}customer_type": VisitDetails.CustomerType.BUSINESS})
        result |= document
    if not {"document_type", "document_number"}.intersection(hidden):
        result |= Q(
            **{f"{prefix}document_type__in": FOREIGN_DOCUMENT_TYPES},
            actionable_document__regex=FOREIGN_DOCUMENT_PATTERN,
        )
    return result


def closure_expired_through(today, months):
    """Find the latest local closure date whose calendar-month period has expired."""
    year, month = divmod(today.year * 12 + today.month - 1 - months, 12)
    if year < date.min.year:
        return None
    last_closure_day = monthrange(year, month + 1)[1]
    if today.day == monthrange(today.year, today.month)[1]:
        # All longer source-month dates clamp to the final day of this month.
        return date(year, month + 1, last_closure_day)
    return date(year, month + 1, min(today.day, last_closure_day))


def has_unresolved_assignment_work(user_id, store):
    """Check assignment blockers without exposing records or relying on UI visibility."""
    if Interaction.objects.filter(agent_id=user_id, ended_at__isnull=True).exists():
        return True
    # The final intervention stays with its original agent even after a task handover.
    follow_ups = Interaction.objects.filter(
        entry__location=store,
        entry__details__follow_up_grant__location=store,
        entry__details__follow_up_grant__role=Role.AGENT,
        entry__details__follow_up_grant__user_id=user_id,
        ended_at__isnull=False,
        transferred=False,
        entry__details__follow_up=True,
    )
    if months := store.organization.visit_retention_months:
        zone = ZoneInfo(store.timezone_name)
        expired = closure_expired_through(timezone.localdate(timezone=zone), months)
        if expired:
            follow_ups = follow_ups.alias(closure_day=TruncDate("ended_at", tzinfo=zone)).filter(
                Q(closure_day__gt=expired)
                | ~Q(entry__details__privacy=VisitDetails.Privacy.ORDINARY)
            )
    if follow_ups.exists():
        return True
    tasks = StandaloneTask.objects.filter(
        location=store,
        assignee__location=store,
        assignee__user_id=user_id,
        assignee__role=Role.AGENT,
        status=StandaloneTask.Status.OPEN,
    )
    if months and expired:
        tasks = tasks.filter(
            Q(created_on__gt=expired) | ~Q(details__privacy=VisitDetails.Privacy.ORDINARY)
        )
    return tasks.exists()


def ordinary_tasks(store, organization, now):
    """Apply the independent task lifetime before search, counts or assignment."""
    if store.organization_id != organization.pk:
        raise PermissionDenied
    tasks = StandaloneTask.objects.filter(
        location=store,
        origin_zone=store.timezone_name,
        created_at__lte=now,
        status=StandaloneTask.Status.OPEN,
        details__privacy=VisitDetails.Privacy.ORDINARY,
    )
    if "follow_up" in effective_hidden_fields(organization):
        return tasks.none()
    if months := organization.visit_retention_months:
        day = now.astimezone(ZoneInfo(store.timezone_name)).date()
        if expired := closure_expired_through(day, months):
            tasks = tasks.filter(created_on__gt=expired)
    elif settings.RECOVERY_PROFILE != "synthetic":
        return tasks.none()
    return tasks


def task_creation_allowed(organization):
    hidden = effective_hidden_fields(organization)
    return (
        not {"follow_up", "notes"}.intersection(hidden)
        and ("phone" not in hidden or "document_number" not in hidden)
        and (bool(organization.visit_retention_months) or settings.RECOVERY_PROFILE == "synthetic")
    )


def pending_tasks(store, organization, now, *, user=None):
    """Select actionable work only under a live originating-store grant."""
    tasks = ordinary_tasks(store, organization, now).filter(
        assignee__location=store, assignee__role=Role.AGENT, assignee__user__is_active=True
    )
    if user is not None:
        tasks = tasks.filter(assignee__in=grants_for(user))
    hidden = effective_hidden_fields(organization)
    if "notes" in hidden:
        return tasks.none()
    return tasks.alias(
        actionable_note=Collate("details__notes", "pg_unicode_fast"),
        actionable_document=Collate("details__document_number", "pg_unicode_fast"),
    ).filter(identifier_filter(hidden, prefix="details__"), actionable_note__regex=NOTE_PATTERN)


def unassigned_tasks(store, organization, now):
    return ordinary_tasks(store, organization, now).filter(assignee__isnull=True)


def ordinary_interventions(interventions, store, organization, now):
    """Apply the same local closure boundary as expiry before the job has run."""
    active = Interaction.objects.filter(entry_id=OuterRef("entry_id"), ended_at__isnull=True)
    interventions = interventions.filter(
        ~Exists(active),
        transferred=False,
        ended_at__lte=now,
        entry__location=store,
        entry__details__privacy=VisitDetails.Privacy.ORDINARY,
    )
    if months := organization.visit_retention_months:
        zone = ZoneInfo(store.timezone_name)
        expired = closure_expired_through(now.astimezone(zone).date(), months)
        if expired:
            interventions = interventions.alias(
                closure_day=TruncDate("ended_at", tzinfo=zone)
            ).filter(closure_day__gt=expired)
    return interventions


def _store_follow_ups(interventions, store, organization, now):
    if store.organization_id != organization.pk:
        raise PermissionDenied
    if "follow_up" in effective_hidden_fields(organization):
        return interventions.none()
    return ordinary_interventions(interventions, store, organization, now).filter(
        entry__details__follow_up=True
    )


def _active_agent_grant(store):
    return Exists(
        LocationGrant.objects.filter(
            pk=OuterRef("entry__details__follow_up_grant_id"),
            location=store,
            role=Role.AGENT,
            user__is_active=True,
        )
    )


def resolvable_interventions(interventions, store, organization, now):
    """Allow an authorized assignee to resolve even an incomplete old task."""
    return _store_follow_ups(interventions, store, organization, now).filter(
        _active_agent_grant(store)
    )


def unassigned_follow_up_ids(store, organization, now):
    """Identify pending work without a live assignment inside an authorized store."""
    tasks = _store_follow_ups(Interaction.objects.all(), store, organization, now)
    return tasks.filter(~_active_agent_grant(store)).values_list("pk", flat=True)


def pending_interventions(interventions, store, organization, now):
    hidden = effective_hidden_fields(organization)
    pending = resolvable_interventions(interventions, store, organization, now)
    if "notes" in hidden:
        return pending.none()
    return pending.alias(
        actionable_note=Collate("entry__details__notes", "pg_unicode_fast"),
        actionable_document=Collate("entry__details__document_number", "pg_unicode_fast"),
    ).filter(identifier_filter(hidden), actionable_note__regex=NOTE_PATTERN)


@transaction.atomic
def reminder(request, location_id):
    store = _location(request.user, location_id, roles=[Role.AGENT], lock=True)
    organization = store.organization
    hidden = effective_hidden_fields(organization)
    if "follow_up" in hidden or not privacy_journal.current():
        return None
    now = timezone.now()
    today = now.astimezone(ZoneInfo(store.timezone_name)).date()
    pending = pending_interventions(
        Interaction.objects.filter(entry__details__follow_up_grant__user=request.user),
        store,
        organization,
        now,
    )
    tasks = pending_tasks(store, organization, now, user=request.user)

    def totals(rows, field):
        metrics = {"total": Count("pk")}
        if "next_contact" not in hidden:
            metrics.update(
                due=Count("pk", filter=Q(**{field: today})),
                overdue=Count("pk", filter=Q(**{f"{field}__lt": today})),
            )
        return rows.aggregate(**metrics)

    counts = totals(pending, CONTACT_DATE)
    for key, value in totals(tasks, "details__next_contact").items():
        counts[key] += value
    dismissed = request.session.get(DISMISSAL, {}).get(str(store.pk)) == today.isoformat()
    return {
        **counts,
        "show_notice": not dismissed and (counts.get("due", 0) or counts.get("overdue", 0)),
    }


@never_cache
@require_POST
@login_required
def dismiss_reminder(request, location_id):
    store = _location(request.user, location_id, roles=[Role.AGENT])
    today = timezone.localdate(timezone=ZoneInfo(store.timezone_name))
    request.session[DISMISSAL] = {
        **request.session.get(DISMISSAL, {}),
        str(store.pk): today.isoformat(),
    }
    return redirect("location-queue", location_id)
