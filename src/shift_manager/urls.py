"""Only health endpoints are exposed in the initial private test app."""

from django.urls import path

from shift_manager import health

urlpatterns = [
    path("health/live/", health.live, name="live"),
    path("health/ready/", health.ready, name="ready"),
]
