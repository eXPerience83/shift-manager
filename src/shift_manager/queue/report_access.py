"""Recheck the live authorization boundary before delivering a materialized report."""

from functools import wraps
from zoneinfo import ZoneInfo

from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.http import HttpResponse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.translation import gettext as _

from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    Organization,
    User,
    VisitExportRestriction,
)
from shift_manager.accounts.permissions import grants_for
from shift_manager.accounts.sessions import (
    VERIFIED,
    session_factor_is_valid,
    session_limits,
    session_time,
)
from shift_manager.queue import privacy_journal
from shift_manager.queue.models import VisitPrivacyCheckpoint


def retry_busy_report(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except DatabaseError as error:
            if getattr(error.__cause__, "sqlstate", None) != "55P03":
                raise
            return HttpResponse(_("Visit details are temporarily unavailable."), status=503)

    return wrapped


def _current_user(request):
    # Staff changes may already hold the user lock while waiting for this store.
    # Never wait for the user while holding the store lock.
    user = (
        User.objects.select_for_update(no_key=True, nowait=True)
        .filter(pk=request.user.pk, is_active=True)
        .first()
    )
    if user is None or user.assignment_revision != request.user.assignment_revision:
        raise PermissionDenied
    session = Session.objects.filter(
        session_key=request.session.session_key, expire_date__gt=timezone.now()
    ).first()
    if session is None:
        raise PermissionDenied
    data = session.get_decoded()
    marker = data.get(VERIFIED)
    if (
        data.get(SESSION_KEY) != str(user.pk)
        or not constant_time_compare(data.get(HASH_SESSION_KEY, ""), user.get_session_auth_hash())
        or not marker
        or not session_factor_is_valid(user, marker)
    ):
        raise PermissionDenied
    # process_view refreshes activity in memory. Django saves it after the view.
    # Only accept that refresh for the same persisted authentication marker.
    active = request.session.get(VERIFIED)
    if not active or marker != {**active, "seen": marker["seen"]}:
        raise PermissionDenied
    idle, absolute = session_limits(user)
    now = session_time()
    seen = max(marker["seen"], active["seen"])
    if not (0 <= now - marker["start"] < absolute and 0 <= now - seen < idle):
        raise PermissionDenied
    return user


@transaction.atomic
def report_scope(request, location_id, *, personal=False, export=False):
    """Compare the same authorization facts on both sides of report generation."""
    store = Location.objects.select_for_update(no_key=True).get(pk=location_id)
    organization = Organization.objects.select_for_update(no_key=True).get(pk=store.organization_id)
    if not privacy_journal.current():
        raise PermissionDenied
    journal = (
        VisitPrivacyCheckpoint.objects.filter(pk=1).values_list("journal_id", "revision").first()
    )
    # A wait for the organization or the journal can outlast the session or
    # change its limits. Read the persisted session and the clock afterwards.
    user = _current_user(request)
    grants = tuple(grants_for(user).filter(location=store).order_by("pk").values_list("pk", "role"))
    if not grants or (personal and not any(role == LocationGrant.Role.AGENT for _, role in grants)):
        raise PermissionDenied
    if export and VisitExportRestriction.denies(organization.pk, store.pk, user.pk):
        raise PermissionDenied
    return (
        grants,
        user.assignment_revision,
        store.organization_id,
        store.timezone_name,
        organization.hidden_visit_fields,
        organization.visit_retention_months,
        journal,
        timezone.localdate(timezone=ZoneInfo(store.timezone_name)),
    )


def require_same_report_scope(request, location_id, initial, *, personal=False, export=False):
    if report_scope(request, location_id, personal=personal, export=export) != initial:
        raise PermissionDenied
