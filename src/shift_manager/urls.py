"""Public shell, PWA assets and health endpoints."""

from django.urls import path

from shift_manager import health, shell
from shift_manager.accounts import staff
from shift_manager.accounts import views as account_views
from shift_manager.queue import views as queue_views

urlpatterns = [
    path("", shell.home, name="home"),
    path("sign-in/", account_views.sign_in, name="sign-in"),
    path("sign-in/verify/", account_views.factor, name="factor"),
    path("sign-out/", account_views.sign_out, name="sign-out"),
    path("queue/", queue_views.locations, name="queue-locations"),
    path("queue/<int:location_id>/", queue_views.location_queue, name="location-queue"),
    path("queue/<int:location_id>/staff/", staff.manage_staff, name="manage-staff"),
    path(
        "queue/<int:location_id>/staff/<int:grant_id>/revoke/",
        staff.revoke_agent,
        name="revoke-agent",
    ),
    path("manifest.webmanifest", shell.manifest, name="manifest"),
    path("service-worker.js", shell.worker, name="service-worker"),
    path("health/live/", health.live, name="live"),
    path("health/ready/", health.ready, name="ready"),
    *(
        path(f"assets/v3/{name}", shell.public_asset, {"name": name})
        for name in shell.PUBLIC_ASSETS
    ),
]
