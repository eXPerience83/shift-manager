"""Recheck the live authorization boundary before delivering a materialized report."""

from datetime import timedelta
from functools import wraps
from json import dumps
from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY
from django.contrib.auth.decorators import login_required
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_POST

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
from shift_manager.queue.service import QUEUE_READ_ROLES, _location


class ReportVerificationRequired(PermissionDenied):
    def __init__(self, *, enrolled):
        self.enrolled = enrolled


class ReportCodeForm(forms.Form):
    code = forms.RegexField(
        r"^[0-9]{6}$",
        label=gettext_lazy("Code"),
        widget=forms.PasswordInput(
            attrs={"autocomplete": "one-time-code", "inputmode": "numeric", "maxlength": 6}
        ),
    )


def with_report_challenge(view):
    @wraps(view)
    def checked(request, location_id, *args, **kwargs):
        try:
            return view(request, location_id, *args, **kwargs)
        except ReportVerificationRequired as required:
            # Drop filters and submitted data. Never replay a search, edit or download.
            return render(
                request,
                "queue/report_verification.html",
                {
                    "location_id": location_id,
                    "form": ReportCodeForm() if required.enrolled else None,
                },
                status=403,
            )

    return checked


@sensitive_post_parameters()
@never_cache
@require_POST
@login_required
def verify_report(request, location_id):
    _location(request.user, location_id, roles=QUEUE_READ_ROLES)
    form = ReportCodeForm(request.POST)
    if form.is_valid():
        try:
            if issue_report_proof(request, location_id, form.cleaned_data["code"]):
                return redirect("daily-report", location_id=location_id)
        except ReportVerificationRequired as error:
            raise PermissionDenied from error
        form.add_error(None, _("The code could not be verified."))
    return render(
        request,
        "queue/report_verification.html",
        {"location_id": location_id, "form": form},
        status=400,
    )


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
    proof = None
    if organization.report_mode == Organization.ReportMode.ALL or (
        export and organization.report_mode == Organization.ReportMode.FILES
    ):
        proof = _current_report_proof(request, user, store, organization)
        if proof is None:
            raise ReportVerificationRequired(enrolled=True)
    return (
        organization.report_revision,
        organization.report_mode,
        organization.report_minutes,
        proof,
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
    return _binding(request, user, store, organization)


def _binding(request, user, store, organization):
    grants = tuple(grants_for(user).order_by("pk").values_list("pk", "location_id", "role"))
    if not any(store_id == store.pk for _, store_id, _ in grants):
        raise PermissionDenied
    generation = Factor.objects.filter(user=user).values_list("generation", flat=True).first()
    if organization.report_mode == Organization.ReportMode.NONE:
        raise PermissionDenied
    if generation is None:
        raise ReportVerificationRequired(enrolled=False)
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


def _current_report_proof(request, user, store, organization):
    _, _, session_digest, digest = _binding(request, user, store, organization)
    now = timezone.now()
    return (
        ReportProof.objects.filter(
            user=user,
            organization=organization,
            session_digest=session_digest,
            scope_digest=digest,
            issued_at__lte=now,
            issued_at__gt=now - timedelta(minutes=organization.report_minutes),
            expires_at__gt=now,
        )
        .values_list("issued_at", "expires_at")
        .first()
    )
