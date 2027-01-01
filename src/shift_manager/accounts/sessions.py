"""Require a live, MFA-verified session wherever Django exposes a user."""

from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY, logout
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Exists, Min, OuterRef, Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from shift_manager.accounts.factors import mfa_configured
from shift_manager.accounts.models import (
    DEFAULT_AGENT_ABSOLUTE_MINUTES,
    DEFAULT_AGENT_IDLE_MINUTES,
    Factor,
    LocationGrant,
    TerritoryGrant,
    User,
)
from shift_manager.accounts.trusted_devices import device_session_is_valid

PENDING = "pending_sign_in"
VERIFIED = "verified_sign_in"
IDLE_SECONDS = DEFAULT_AGENT_IDLE_MINUTES * 60
ABSOLUTE_SECONDS = DEFAULT_AGENT_ABSOLUTE_MINUTES * 60


def session_time():
    return int(timezone.now().timestamp())


def password_only_accounts():
    """Unenrolled accounts allowed to authenticate using only their password."""
    grants = LocationGrant.objects.filter(user_id=OuterRef("pk"))
    requiring_mfa = grants.filter(
        ~Q(role=LocationGrant.Role.AGENT) | Q(location__organization__agent_mfa_required=True)
    )
    return User.objects.filter(
        Exists(grants),
        ~Exists(requiring_mfa),
        ~Exists(TerritoryGrant.objects.filter(user_id=OuterRef("pk"))),
        is_active=True,
        is_staff=False,
        is_superuser=False,
        factor__isnull=True,
    )


def password_only_policy(user):
    """Return one policy snapshot for an eligible unenrolled agent."""
    grants = LocationGrant.objects.filter(user__in=password_only_accounts(), user=user)
    return (
        dict(
            (str(grant), revision)
            for grant, revision in grants.values_list(
                "pk", "location__organization__agent_mfa_revision"
            )
        )
        or None
    )


def session_factor_is_valid(user, marker):
    if marker.get("assignment_revision", 0) != user.assignment_revision:
        return False
    if generation := marker.get("generation"):
        return Factor.objects.filter(user=user, generation=generation).exists()
    if device_id := marker.get("trusted_device"):
        return device_session_is_valid(user, device_id)
    policy = marker.get("password_only_policy")
    if not policy or policy != password_only_policy(user):
        return False
    # Freeze the session's grant scope before views read current assignments.
    user._session_agent_grants = tuple(policy)
    return True


def session_limits(user):
    if user.is_staff or user.is_superuser or TerritoryGrant.objects.filter(user=user).exists():
        return IDLE_SECONDS, ABSOLUTE_SECONDS
    limits = LocationGrant.objects.filter(user=user).aggregate(
        privileged=Count("pk", filter=~Q(role=LocationGrant.Role.AGENT)),
        idle=Min("location__organization__agent_idle_minutes"),
        absolute=Min("location__organization__agent_absolute_minutes"),
    )
    if limits["privileged"] or limits["idle"] is None:
        return IDLE_SECONDS, ABSOLUTE_SECONDS
    return limits["idle"] * 60, limits["absolute"] * 60


def current_session_user(request, *, nowait=False):
    """Recheck the persisted session while holding the user lock inside a transaction."""
    user = (
        User.objects.select_for_update(no_key=True, nowait=nowait)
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


class MFASessionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.session.get(SESSION_KEY) is not None:
            marker = request.session.get(VERIFIED)
            now = session_time()
            if (
                not request.is_secure()
                or not mfa_configured()
                or not request.user.is_authenticated
                or not marker
                or not session_factor_is_valid(request.user, marker)
            ):
                logout(request)
            else:
                idle, absolute = session_limits(request.user)
                if not (0 <= now - marker["start"] < absolute and 0 <= now - marker["seen"] < idle):
                    logout(request)
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        # A background queue read must not keep an unattended session alive.
        if request.resolver_match.url_name != "queue-snapshot":
            marker = request.session.get(VERIFIED)
            now = session_time()
            if marker and request.user.is_authenticated and now - marker["seen"] >= 30:
                request.session[VERIFIED] = {**marker, "seen": now}
