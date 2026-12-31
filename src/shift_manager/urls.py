"""Public shell, PWA assets and health endpoints."""

from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.views.i18n import set_language

from shift_manager import health, shell
from shift_manager.accounts import (
    grants,
    invitations,
    platform,
    reassignment,
    staff,
    territories,
    trusted_devices,
)
from shift_manager.accounts import views as account_views
from shift_manager.queue import (
    agenda,
    catalog,
    coordination,
    details,
    exports,
    follow_up,
    report_access,
    reports,
    standalone,
)
from shift_manager.queue import views as queue_views

urlpatterns = [
    path("language/", never_cache(require_POST(set_language)), name="set_language"),
    path("", shell.home, name="home"),
    path("sign-in/", account_views.sign_in, name="sign-in"),
    path("sign-in/verify/", account_views.factor, name="factor"),
    path("sign-out/", account_views.sign_out, name="sign-out"),
    path(
        "password/change/reauthenticate/",
        account_views.reauthenticate_password_change,
        name="reauthenticate-password-change",
    ),
    path("password/change/", account_views.change_password, name="change-staff-password"),
    path("activate/", invitations.activate, name="activate-staff"),
    path("activate/setup/", invitations.activate, {"setup": True}, name="activate-staff-setup"),
    path("trusted-devices/", trusted_devices.devices, name="trusted-devices"),
    path(
        "trusted-devices/<int:device_id>/revoke/",
        trusted_devices.revoke_device,
        name="revoke-trusted-device",
    ),
    path("organizations/", platform.organizations, name="platform-organizations"),
    path("organizations/identity/", platform.display_identity, name="instance-identity"),
    path(
        "organizations/<int:organization_id>/identity/",
        platform.display_identity,
        name="organization-identity",
    ),
    path("organizations/<int:organization_id>/", platform.stores, name="platform-stores"),
    path(
        "organizations/<int:organization_id>/territories/",
        territories.manage,
        name="platform-territories",
    ),
    path(
        "organizations/<int:organization_id>/appearance/",
        platform.appearance,
        name="organization-appearance",
    ),
    path(
        "organizations/<int:organization_id>/agent-mfa/",
        platform.agent_mfa_policy,
        name="agent-mfa-policy",
    ),
    path(
        "organizations/<int:organization_id>/agent-login/",
        platform.agent_login_policy,
        name="agent-login-policy",
    ),
    path(
        "organizations/<int:organization_id>/report-policy/",
        platform.report_policy,
        name="report-policy",
    ),
    path(
        "organizations/<int:organization_id>/agent-sessions/",
        platform.agent_session_policy,
        name="agent-session-policy",
    ),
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
    path(
        "organizations/<int:organization_id>/stores/<int:location_id>/agents/<int:grant_id>/move/",
        reassignment.reassign,
        name="reassign-agent",
    ),
    path(
        "organizations/<int:organization_id>/visit-fields/",
        details.configure_fields,
        name="visit-fields",
    ),
    path(
        "organizations/<int:organization_id>/visit-retention/",
        platform.visit_retention,
        name="visit-retention",
    ),
    path(
        "organizations/<int:organization_id>/visit-exports/",
        exports.restrictions,
        name="export-restrictions",
    ),
    path(
        "organizations/<int:organization_id>/visit-exports/<int:restriction_id>/lift/",
        exports.lift_restriction,
        name="lift-export-restriction",
    ),
    path(
        "organizations/<int:organization_id>/carriers/",
        catalog.carrier_catalog,
        name="organization-carriers",
    ),
    path(
        "organizations/<int:organization_id>/carriers/<int:carrier_id>/",
        catalog.carrier_catalog,
        name="edit-carrier",
    ),
    path("catalogs/", catalog.catalog_index, name="category-catalogs"),
    path("catalogs/<int:organization_id>/", catalog.catalog, name="organization-catalog"),
    path(
        "catalogs/<int:organization_id>/<int:category_id>/", catalog.catalog, name="edit-category"
    ),
    path("queue/", queue_views.locations, name="queue-locations"),
    path(
        "coordination/<int:organization_id>/",
        coordination.territory_coordination,
        name="territory-coordination",
    ),
    path(
        "coordination/<int:organization_id>/verify/",
        coordination.verify_coordination,
        name="verify-coordination",
    ),
    path("queue/<int:location_id>/", queue_views.location_queue, name="location-queue"),
    path("queue/<int:location_id>/snapshot/", queue_views.snapshot, name="queue-snapshot"),
    path("queue/<int:location_id>/staff/", staff.manage_staff, name="manage-staff"),
    path("queue/<int:location_id>/staff/invite/", invitations.invite, name="invite-agent"),
    path(
        "queue/<int:location_id>/staff/<int:grant_id>/revoke/",
        staff.revoke_agent,
        name="revoke-agent",
    ),
    path(
        "queue/<int:location_id>/visits/<int:entry_id>/<int:interaction_id>/close/",
        details.close_with_details,
        name="close-visit-details",
    ),
    path("queue/<int:location_id>/tasks/new/", standalone.task_action, name="new-task"),
    path("queue/<int:location_id>/tasks/<int:task_id>/", standalone.task_action, name="my-task"),
    path("queue/<int:location_id>/visits/", details.my_visits, name="my-visits"),
    path("queue/<int:location_id>/follow-ups/", agenda.weekly_agenda, name="my-follow-up-agenda"),
    path(
        "queue/<int:location_id>/follow-ups/<int:interaction_id>/",
        details.my_visits,
        {"task_only": True},
        name="my-follow-up",
    ),
    path(
        "queue/<int:location_id>/follow-ups/unassigned/",
        agenda.unassigned_follow_ups,
        name="unassigned-follow-ups",
    ),
    path(
        "queue/<int:location_id>/follow-ups/assign/",
        staff.assign_follow_ups,
        name="assign-follow-ups",
    ),
    path(
        "queue/<int:location_id>/follow-ups/store/",
        agenda.weekly_agenda,
        {"team": True},
        name="store-follow-up-agenda",
    ),
    path(
        "queue/<int:location_id>/follow-ups/dismiss/",
        follow_up.dismiss_reminder,
        name="dismiss-follow-up-reminder",
    ),
    path(
        "queue/<int:location_id>/visits/<int:interaction_id>/",
        details.my_visits,
        name="my-visit",
    ),
    path("queue/<int:location_id>/reports/", reports.daily_report, name="daily-report"),
    path(
        "queue/<int:location_id>/coordination/",
        coordination.coordination,
        name="coordination",
    ),
    path(
        "queue/<int:location_id>/reports/verify/",
        report_access.verify_report,
        name="verify-report",
    ),
    path(
        "queue/<int:location_id>/visits/export/",
        exports.export_my_visits,
        name="export-my-visits",
    ),
    path("manifest.webmanifest", shell.manifest, name="manifest"),
    path("service-worker.js", shell.worker, name="service-worker"),
    path("health/live/", health.live, name="live"),
    path("health/ready/", health.ready, name="ready"),
    *(
        path(f"assets/{shell.ASSET_REVISION}/{name}", shell.public_asset, {"name": name})
        for name in shell.PUBLIC_ASSETS
    ),
]
