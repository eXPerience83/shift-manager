"""Recheck the live authorization boundary before delivering a materialized report."""

from datetime import timedelta
from json import dumps
from zoneinfo import ZoneInfo

from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

from shift_manager.accounts.factors import verify_factor
from shift_manager.accounts.models import (
    Factor,
    Location,
    LocationGrant,
    Organization,
    ReportProof,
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


def _current_user(request):
    user = (
        User.objects.select_for_update(no_key=True)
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
    idle, absolute = session_limits(user)
    now = session_time()
    if not (0 <= now - marker["start"] < absolute and 0 <= now - marker["seen"] < idle):
        raise PermissionDenied
    return user


@transaction.atomic
def report_scope(request, location_id, *, personal=False, export=False):
    """Compare the same authorization facts on both sides of report generation."""
    store = Location.objects.select_for_update(no_key=True).get(pk=location_id)
    user = _current_user(request)
    organization = Organization.objects.select_for_update(no_key=True).get(pk=store.organization_id)
    grants = tuple(grants_for(user).filter(location=store).order_by("pk").values_list("pk", "role"))
    if not grants or (personal and not any(role == LocationGrant.Role.AGENT for _, role in grants)):
        raise PermissionDenied
    if export and VisitExportRestriction.denies(organization.pk, store.pk, user.pk):
        raise PermissionDenied
    if not privacy_journal.current():
        raise PermissionDenied
    journal = (
        VisitPrivacyCheckpoint.objects.filter(pk=1).values_list("journal_id", "revision").first()
    )
    return (
        user.assignment_revision,
        grants,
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


def _proof_binding(request, location_id):
    # Re-read the live grant set and factor, including restrictions of a device session.
    store = Location.objects.select_for_update(no_key=True).get(pk=location_id)
    user = _current_user(request)
    organization = Organization.objects.select_for_update(no_key=True).get(pk=store.organization_id)
    grants = tuple(grants_for(user).order_by("pk").values_list("pk", "location_id", "role"))
    if not any(store_id == store.pk for _, store_id, _ in grants):
        raise PermissionDenied
    generation = Factor.objects.filter(user=user).values_list("generation", flat=True).first()
    if generation is None or organization.report_mode == Organization.ReportMode.NONE:
        raise PermissionDenied
    session_digest = salted_hmac(
        "queue.report-session", request.session.session_key, algorithm="sha256"
    ).hexdigest()
    scope = (
        session_digest,
        user.pk,
        user.assignment_revision,
        str(generation),
        organization.pk,
        organization.report_mode,
        organization.report_minutes,
        organization.report_revision,
        grants,
    )
    digest = salted_hmac("queue.report-scope", dumps(scope), algorithm="sha256").hexdigest()
    return organization, generation, session_digest, digest


@sensitive_variables("code")
def issue_report_proof(request, location_id, code):
    # Finish the verifier transaction before attempting to persist a proof.
    # A failed write must never return the one-use TOTP step to the caller.
    with transaction.atomic():
        initial = _proof_binding(request, location_id)
    if verify_factor(request.user, code, recovery=False) != initial[1]:
        return False
    with transaction.atomic():
        organization, generation, session_digest, digest = _proof_binding(request, location_id)
        if initial[1:] != (generation, session_digest, digest):
            raise PermissionDenied
        now = timezone.now()
        ReportProof.objects.update_or_create(
            user=request.user,
            organization=organization,
            session_digest=session_digest,
            defaults={
                "issued_at": now,
                "expires_at": now + timedelta(minutes=organization.report_minutes),
                "scope_digest": digest,
            },
        )
    return True


@transaction.atomic
def report_proof_valid(request, location_id):
    organization, _, session_digest, digest = _proof_binding(request, location_id)
    now = timezone.now()
    return ReportProof.objects.filter(
        user=request.user,
        organization=organization,
        session_digest=session_digest,
        scope_digest=digest,
        issued_at__lte=now,
        issued_at__gt=now - timedelta(minutes=organization.report_minutes),
        expires_at__gt=now,
    ).exists()
