"""Public shell and its explicitly published local assets."""

import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.db import DatabaseError, transaction
from django.http import FileResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import pgettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from shift_manager.accounts.models import InstanceIdentity, LocationGrant, Palette
from shift_manager.accounts.permissions import coordination_organizations, grants_for
from shift_manager.accounts.recovery import cutover_current
from shift_manager.build_identity import installed_identity
from shift_manager.queue.field_policy import effective_hidden_fields
from shift_manager.queue.follow_up import visit_return
from shift_manager.queue.service import QUEUE_READ_ROLES

ASSETS = Path(__file__).with_name("pwa")
PUBLIC_ASSETS = {
    "shell.css": "text/css",
    "shell.js": "text/javascript",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
    "licenses.txt": "text/plain; charset=utf-8",
}

REVISION_INPUTS = (
    *sorted(PUBLIC_ASSETS.keys() - {"licenses.txt"}),
    "manifest.webmanifest",
    "worker.js",
)
PROJECT_ROOT = ASSETS.parents[2]
NOTICE = (PROJECT_ROOT / "NOTICE").read_bytes()
REQUIRED_NOTICE = NOTICE.decode("utf-8").strip()
LICENSE = (PROJECT_ROOT / "LICENSE.md").read_bytes()
REVISION_TOKEN = b"__ASSET_REVISION__"


def load_assets(directory=ASSETS):
    assets = {name: (directory / name).read_bytes() for name in REVISION_INPUTS}
    assets["licenses.txt"] = LICENSE + b"\n" + NOTICE
    return assets


def asset_revision(assets):
    """Fingerprint exact packaged public assets and the worker/manifest templates."""
    digest = sha256()
    for name in sorted(assets):
        digest.update(name.encode("ascii") + b"\0")
        digest.update(sha256(assets[name]).digest())
    return digest.hexdigest()


# Serve the same small, immutable byte snapshot used to compute its URL, even
# if a local development checkout changes on disk before the process restarts.
PACKAGED_ASSETS = load_assets()
ASSET_REVISION = asset_revision(PACKAGED_ASSETS)
ASSET_BASE = f"/assets/{ASSET_REVISION}"
BUILD_IDENTITY = installed_identity()


def navigation(request):
    """Build shell links from the same effective grants as the destinations."""
    user = request.user
    if not user.is_authenticated:
        return {}
    match = request.resolver_match
    route = match.url_name if match else None
    location_id = match.kwargs.get("location_id") if match else None
    grants = list(grants_for(user).select_related("location__organization"))
    role = LocationGrant.Role
    locations = {grant.location_id for grant in grants if grant.role in QUEUE_READ_ROLES}
    scoped = [grant for grant in grants if grant.location_id == location_id]
    roles = {grant.role for grant in scoped}
    store = scoped[0].location if scoped else None
    operational = bool(roles.intersection(QUEUE_READ_ROLES))
    administrative = route in {
        "manage-staff",
        "invite-agent",
        "revoke-agent",
        "unassigned-follow-ups",
        "assign-follow-ups",
        "store-follow-up-agenda",
    }
    agent = role.AGENT in roles and not administrative
    show_agenda = False
    show_pending = False
    links = []

    def add(name, label, icon, *, active=None, query="", location=False):
        href = reverse(name, args=[location_id] if location else None)
        links.append(
            {
                "href": href + query,
                "label": label,
                "icon": icon,
                "current": route == name if active is None else active,
            }
        )

    if operational:
        hidden = effective_hidden_fields(store.organization)
        pending = request.GET.get("pending") == "1"
        origin = (
            visit_return(store, hidden, request.GET)[0]
            if route in {"my-visit", "my-follow-up", "my-task", "new-task"}
            else None
        )
        if route in {"my-follow-up", "my-task", "new-task"} and origin != "agenda":
            origin = "pending"
        add(
            "location-queue",
            pgettext("primary navigation", "Queue"),
            "▤",
            location=True,
            active=route in {"location-queue", "close-visit-details"},
        )
        if role.LOCATION_ADMIN in roles and not agent:
            add(
                "manage-staff",
                _("Manage agents"),
                "♙",
                location=True,
                active=route
                in {
                    "manage-staff",
                    "invite-agent",
                    "revoke-agent",
                    "unassigned-follow-ups",
                    "assign-follow-ups",
                },
            )
        show_agenda = not {"follow_up", "next_contact"}.intersection(hidden) and (
            agent or role.LOCATION_ADMIN in roles
        )
        if show_agenda:
            if agent:
                add(
                    "my-follow-up-agenda",
                    _("Agenda"),
                    "□",
                    location=True,
                    active=route == "my-follow-up-agenda" or origin == "agenda",
                )
            else:
                add("store-follow-up-agenda", _("Agenda"), "□", location=True)
        show_pending = agent and "follow_up" not in hidden
        if show_pending:
            add(
                "my-visits",
                pgettext("primary navigation", "Pending follow-ups"),
                "◷",
                location=True,
                query="?pending=1",
                active=(route == "my-visits" and pending) or origin == "pending",
            )
        add(
            "daily-report",
            _("Reports"),
            "▥",
            location=True,
            active=route in {"daily-report", "coordination", "verify-report"}
            or (route == "my-visit" and origin not in {"agenda", "pending"})
            or (route == "my-visits" and not pending),
        )
    coordinates = coordination_organizations(user).exists()
    if not agent:
        if locations or coordinates:
            add("queue-locations", _("Stores"), "▦")
        if user.is_superuser:
            add(
                "platform-organizations",
                _("Organizations"),
                "▣",
                active=route
                in {
                    "platform-organizations",
                    "platform-stores",
                    "instance-identity",
                    "organization-identity",
                },
            )
    choose_scope = (
        len(locations) > 1
        or coordinates
        or user.is_superuser
        or (agent and role.LOCATION_ADMIN in roles)
    )
    has_stores = bool(locations)
    team_link = role.LOCATION_ADMIN in roles
    navigation_state = {
        # Snapshot and full-page routes differ in their active-link marker, so
        # compare the rendered destinations but not route-specific current state.
        "links": [(link["href"], link["label"], link["icon"]) for link in links],
        # These values drive the scope selector, user-menu destinations and palette.
        "store": (store.pk, store.name) if store else None,
        "scope": (choose_scope, has_stores),
        "menu": (agent, team_link, user.is_superuser, user.get_username()),
        "palette": store.organization.appearance_palette if store else None,
        "identity": store.organization.display_name or instance_name() if store else None,
    }
    refresh_state = sha256(
        json.dumps(navigation_state, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "shell_links": links,
        "shell_store": store if operational else None,
        "shell_agent": agent,
        "shell_agenda_visible": show_agenda,
        "shell_pending_visible": show_pending,
        "shell_choose_scope": choose_scope,
        "shell_has_stores": has_stores,
        "shell_team_link": team_link,
        "shell_navigation_state": refresh_state,
    }


def instance_name(*, public_manifest=False):
    try:
        # A failed optional lookup must not abort a write that is rendering its response.
        with transaction.atomic():
            if public_manifest and not cutover_current():
                return None
            return (
                InstanceIdentity.objects.filter(pk=1).values_list("display_name", flat=True).first()
            )
    except DatabaseError:
        # Keep the packaged public shell usable while the database is unavailable.
        return None


def site_metadata(request):
    return {
        **navigation(request),
        "instance_name": instance_name() or "Shift Manager",
        "app_version": settings.APP_VERSION,
        "build_identity": BUILD_IDENTITY,
        "palettes": Palette.choices,
        "asset_base": ASSET_BASE,
    }


@require_safe
@never_cache
def home(request):
    if request.user.is_authenticated and not request.user.is_superuser:
        grants = list(grants_for(request.user).values_list("role", "location_id"))
        if coordination_organizations(request.user).exists():
            return redirect("queue-locations")
        if len(grants) == 1 and grants[0][0] in QUEUE_READ_ROLES:
            return redirect("location-queue", grants[0][1])
    return render(request, "shell.html")


@require_safe
def public_asset(request, name):
    response = asset_response(PACKAGED_ASSETS[name], PUBLIC_ASSETS[name])
    response["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


def revision_response(name, content_type):
    content = PACKAGED_ASSETS[name].replace(REVISION_TOKEN, ASSET_REVISION.encode("ascii"))
    return asset_response(content, content_type)


def asset_response(content, content_type):
    response = FileResponse(BytesIO(content), content_type=content_type)
    response["Link"] = f'<{ASSET_BASE}/licenses.txt>; rel="license"'
    response["X-Required-Notice"] = REQUIRED_NOTICE
    return response


@require_safe
@never_cache
def manifest(request):
    name = instance_name(public_manifest=True)
    if not name:
        return revision_response("manifest.webmanifest", "application/manifest+json")
    content = PACKAGED_ASSETS["manifest.webmanifest"].replace(
        REVISION_TOKEN, ASSET_REVISION.encode("ascii")
    )
    manifest_data = json.loads(content)
    manifest_data.update(name=name, short_name=name)
    return asset_response(
        json.dumps(manifest_data, ensure_ascii=False).encode(), "application/manifest+json"
    )


@require_safe
@never_cache
def worker(request):
    return revision_response("worker.js", "text/javascript")
