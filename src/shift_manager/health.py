"""Minimal health endpoints without diagnostic or database data disclosure."""

from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from shift_manager.queue import privacy_journal


@never_cache
@require_safe
def live(request):
    return JsonResponse({"status": "ok"})


@never_cache
@require_safe
def ready(request):
    try:
        if privacy_journal.current():
            return JsonResponse({"status": "ok"})
    except DatabaseError:
        pass
    return JsonResponse({"status": "unavailable"}, status=503)
