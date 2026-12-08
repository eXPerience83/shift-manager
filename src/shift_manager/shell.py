"""Public shell and its explicitly published local assets."""

from pathlib import Path

from django.conf import settings
from django.http import FileResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from shift_manager.accounts.models import Palette

ASSETS = Path(__file__).with_name("pwa")
PUBLIC_ASSETS = {
    "shell.css": "text/css",
    "shell.js": "text/javascript",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
}


def site_metadata(_request):
    return {"app_version": settings.APP_VERSION, "palettes": Palette.choices}


@require_safe
@never_cache
def home(request):
    return render(request, "shell.html")


@require_safe
def public_asset(request, name):
    response = FileResponse((ASSETS / name).open("rb"), content_type=PUBLIC_ASSETS[name])
    response["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


@require_safe
@never_cache
def manifest(request):
    return FileResponse(
        (ASSETS / "manifest.webmanifest").open("rb"), content_type="application/manifest+json"
    )


@require_safe
@never_cache
def worker(request):
    return FileResponse((ASSETS / "worker.js").open("rb"), content_type="text/javascript")
