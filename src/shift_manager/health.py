"""Minimal health endpoints without diagnostic or database data disclosure."""

from django.conf import settings
from django.db import DatabaseError
from django.http import JsonResponse
from django.urls import Resolver404, resolve, reverse
from django.utils.cache import add_never_cache_headers
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from shift_manager import shell
from shift_manager.accounts.recovery import cutover_current
from shift_manager.queue import privacy_journal


def _unavailable():
    response = JsonResponse({"status": "unavailable"}, status=503)
    add_never_cache_headers(response)
    return response


def _ready():
    try:
        return cutover_current() and privacy_journal.current()
    except DatabaseError:
        return False


class RecoveryGateMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if settings.RECOVERY_PROFILE == "synthetic":
            try:
                view = resolve(request.path_info).func
            except Resolver404:
                return self.get_response(request)
            if view not in (live, ready, shell.manifest, shell.worker, shell.public_asset):
                try:
                    if not cutover_current():
                        return _unavailable()
                except DatabaseError:
                    return _unavailable()
        elif request.path_info not in (reverse("live"), reverse("ready")) and not _ready():
            return _unavailable()
        return self.get_response(request)


@never_cache
@require_safe
def live(request):
    return JsonResponse({"status": "ok"})


@never_cache
@require_safe
def ready(request):
    if _ready():
        return JsonResponse({"status": "ok"})
    return _unavailable()
