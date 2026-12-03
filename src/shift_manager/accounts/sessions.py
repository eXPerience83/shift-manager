"""Require a live, MFA-verified session wherever Django exposes a user."""

from django.contrib.auth import SESSION_KEY, logout
from django.utils import timezone

from shift_manager.accounts.factors import mfa_configured
from shift_manager.accounts.models import Factor

PENDING = "pending_sign_in"
VERIFIED = "verified_sign_in"
IDLE_SECONDS = 15 * 60
ABSOLUTE_SECONDS = 8 * 60 * 60


def session_time():
    return int(timezone.now().timestamp())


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
                or not Factor.objects.filter(
                    user=request.user, generation=marker["generation"]
                ).exists()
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
