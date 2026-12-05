"""Eligibility for ordinary visit details and pending follow-ups."""

from calendar import monthrange
from datetime import date
from zoneinfo import ZoneInfo

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.db.models.functions import TruncDate
from django.shortcuts import redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from shift_manager.accounts.models import LocationGrant
from shift_manager.queue import privacy_journal
from shift_manager.queue.models import Interaction, VisitDetails
from shift_manager.queue.service import Role, _location

CONTACT_DATE = "entry__details__next_contact"
DISMISSAL = "follow_up_dismissal"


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


def pending_interventions(interventions, store, organization, now):
    if "follow_up" in organization.hidden_visit_fields:
        return interventions.none()
    grant = LocationGrant.objects.filter(
        location=store, user_id=OuterRef("agent_id"), role=Role.AGENT
    )
    return ordinary_interventions(interventions, store, organization, now).filter(
        Exists(grant), agent__is_active=True, entry__details__follow_up=True
    )


@transaction.atomic
def reminder(request, location_id):
    store = _location(request.user, location_id, roles=[Role.AGENT], lock=True)
    organization = store.organization
    if "follow_up" in organization.hidden_visit_fields or not privacy_journal.current():
        return None
    now = timezone.now()
    today = now.astimezone(ZoneInfo(store.timezone_name)).date()
    pending = pending_interventions(
        Interaction.objects.filter(agent=request.user), store, organization, now
    )
    metrics = {"total": Count("pk")}
    show_dates = "next_contact" not in organization.hidden_visit_fields
    if show_dates:
        metrics.update(
            due=Count("pk", filter=Q(**{CONTACT_DATE: today})),
            overdue=Count("pk", filter=Q(**{f"{CONTACT_DATE}__lt": today})),
        )
    counts = pending.aggregate(**metrics)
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
