"""Public shell, PWA assets and health endpoints."""

from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.views.i18n import set_language

from shift_manager import health, shell
from shift_manager.accounts import grants, platform, staff
from shift_manager.accounts import views as account_views
from shift_manager.queue import catalog
from shift_manager.queue import views as queue_views

urlpatterns = [
    path("language/", never_cache(require_POST(set_language)), name="set_language"),
    path("", shell.home, name="home"),
    path("sign-in/", account_views.sign_in, name="sign-in"),
    path("sign-in/verify/", account_views.factor, name="factor"),
    path("sign-out/", account_views.sign_out, name="sign-out"),
    path("organizations/", platform.organizations, name="platform-organizations"),
    path("organizations/<int:organization_id>/", platform.stores, name="platform-stores"),
    path(
        "organizations/<int:organization_id>/stores/<int:location_id>/roles/",
        grants.manage,
        name="platform-roles",
    ),
    path(
        "organizations/<int:organization_id>/stores/<int:location_id>/roles/<int:grant_id>/revoke/",
        grants.revoke,
        name="revoke-platform-role",
    ),
    path("catalogs/", catalog.catalog_index, name="category-catalogs"),
    path("catalogs/<int:organization_id>/", catalog.catalog, name="organization-catalog"),
    path(
        "catalogs/<int:organization_id>/<int:category_id>/", catalog.catalog, name="edit-category"
    ),
    path("queue/", queue_views.locations, name="queue-locations"),
    path("queue/<int:location_id>/", queue_views.location_queue, name="location-queue"),
    path("queue/<int:location_id>/snapshot/", queue_views.snapshot, name="queue-snapshot"),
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
        path(f"assets/v8/{name}", shell.public_asset, {"name": name})
        for name in shell.PUBLIC_ASSETS
    ),
]
