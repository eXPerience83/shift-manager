"""Public shell and its explicitly published local assets."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.http import FileResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from shift_manager.accounts.models import Palette
from shift_manager.build_identity import installed_identity

ASSETS = Path(__file__).with_name("pwa")
PUBLIC_ASSETS = {
    "shell.css": "text/css",
    "shell.js": "text/javascript",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
}

REVISION_INPUTS = (*sorted(PUBLIC_ASSETS), "manifest.webmanifest", "worker.js")
REVISION_TOKEN = b"__ASSET_REVISION__"


def load_assets(directory=ASSETS):
    return {name: (directory / name).read_bytes() for name in REVISION_INPUTS}


def asset_revision(assets):
    """Fingerprint exact packaged public assets and the worker/manifest templates."""
    digest = sha256()
    for name in REVISION_INPUTS:
        digest.update(name.encode("ascii") + b"\0")
        digest.update(sha256(assets[name]).digest())
    return digest.hexdigest()


# Serve the same small, immutable byte snapshot used to compute its URL, even
# if a local development checkout changes on disk before the process restarts.
PACKAGED_ASSETS = load_assets()
ASSET_REVISION = asset_revision(PACKAGED_ASSETS)
ASSET_BASE = f"/assets/{ASSET_REVISION}"
BUILD_IDENTITY = installed_identity()


def site_metadata(_request):
    return {
        "app_version": settings.APP_VERSION,
        "build_identity": BUILD_IDENTITY,
        "palettes": Palette.choices,
        "asset_base": ASSET_BASE,
    }


@require_safe
@never_cache
def home(request):
    return render(request, "shell.html")


@require_safe
def public_asset(request, name):
    response = FileResponse(BytesIO(PACKAGED_ASSETS[name]), content_type=PUBLIC_ASSETS[name])
    response["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


def revision_response(name, content_type):
    content = PACKAGED_ASSETS[name].replace(REVISION_TOKEN, ASSET_REVISION.encode("ascii"))
    return FileResponse(BytesIO(content), content_type=content_type)


@require_safe
@never_cache
def manifest(request):
    return revision_response("manifest.webmanifest", "application/manifest+json")


@require_safe
@never_cache
def worker(request):
    return revision_response("worker.js", "text/javascript")
