"""Require a live, MFA-verified session wherever Django exposes a user."""

from django.contrib.auth import SESSION_KEY, logout
from django.utils import timezone

from shift_manager.accounts.factors import mfa_configured
from shift_manager.accounts.models import Factor, LocationGrant

PENDING = "pending_sign_in"
VERIFIED = "verified_sign_in"
IDLE_SECONDS = 15 * 60
ABSOLUTE_SECONDS = 8 * 60 * 60


def session_time():
    return int(timezone.now().timestamp())


def password_only_policy(user):
    """Return the effective policy snapshot only for eligible unenrolled agents."""
    grants = list(
        LocationGrant.objects.filter(
            user=user,
            user__is_active=True,
            user__is_staff=False,
            user__is_superuser=False,
            user__factor__isnull=True,
        ).values_list(
            "pk",
            "role",
            "location__organization__agent_mfa_required",
            "location__organization__agent_mfa_revision",
        )
    )
    if not grants or any(
        role != LocationGrant.Role.AGENT or required for _, role, required, _ in grants
    ):
        return None
    return {str(grant): revision for grant, _, _, revision in grants}


def session_factor_is_valid(user, marker):
    if generation := marker.get("generation"):
        return Factor.objects.filter(user=user, generation=generation).exists()
    policy = marker.get("password_only_policy")
    if not policy or policy != password_only_policy(user):
        return False
    # Freeze the session's grant scope before views read current assignments.
    user._session_agent_grants = tuple(policy)
    return True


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
                or not 0 <= now - marker["start"] < ABSOLUTE_SECONDS
                or not 0 <= now - marker["seen"] < IDLE_SECONDS
                or not session_factor_is_valid(request.user, marker)
            ):
                logout(request)
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        # A background queue read must not keep an unattended session alive.
        if request.resolver_match.url_name != "queue-snapshot":
            marker = request.session.get(VERIFIED)
            now = session_time()
            if marker and request.user.is_authenticated and now - marker["seen"] >= 30:
                request.session[VERIFIED] = {**marker, "seen": now}
