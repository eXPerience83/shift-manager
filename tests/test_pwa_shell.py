"""Verify the shell's public routes and explicit cache boundary."""

import json

import pytest
from django.test import Client

pytestmark = pytest.mark.django_db


def test_shell_and_worker_require_revalidation_without_storage():
    client = Client()
    home = client.get("/")
    assert home.status_code == 200
    assert b'<link rel="manifest" href="/manifest.webmanifest">' in home.content
    assert b'<option value="organization">Organization default</option>' in home.content
    assert "no-store" in home.headers["Cache-Control"]

    worker = client.get("/service-worker.js")
    assert worker.status_code == 200
    assert worker.headers["Content-Type"] == "text/javascript"
    assert "no-store" in worker.headers["Cache-Control"]
    assert client.post("/service-worker.js").status_code == 405

    shell_script = client.get("/assets/v21/shell.js")
    assert shell_script.status_code == 200
    script = b"".join(shell_script.streaming_content)
    assert b"countDjangoStrippedCharacters(notes.value)" in script
    assert b"codePoint === 0x85" in script and b"codePoint === 0x200a" in script
    assert b"notes.value.trim()" not in script and b"codePoint === 0xfeff" not in script


def test_manifest_icons_and_public_asset_allowlist():
    client = Client()
    shell = client.get("/")
    worker = client.get("/service-worker.js")
    shell_content = shell.content
    worker_content = b"".join(worker.streaming_content)
    manifest = client.get("/manifest.webmanifest")
    assert manifest.headers["Content-Type"] == "application/manifest+json"

    data = json.loads(b"".join(manifest.streaming_content))
    assert data["start_url"] == "/"
    assert data["display"] == "standalone"
    assert [icon["src"] for icon in data["icons"]] == [
        "/assets/v21/icon-192.png",
        "/assets/v21/icon-512.png",
    ]
    for asset in (
        "/assets/v21/shell.css",
        "/assets/v21/shell.js",
        "/assets/v21/icon-192.png",
        "/assets/v21/icon-512.png",
    ):
        assert asset.encode() in worker_content
    assert b'const version = prefix + "v21";' in worker_content
    for asset in ("/assets/v21/shell.css", "/assets/v21/shell.js", "/assets/v21/icon-192.png"):
        assert asset.encode() in shell_content

    for icon in data["icons"]:
        response = client.get(icon["src"])
        assert response.status_code == 200
        assert response.headers["Content-Type"] == "image/png"
        assert "immutable" in response.headers["Cache-Control"]
        png = b"".join(response.streaming_content)
        size = int.from_bytes(png[16:20])
        assert icon["sizes"] == f"{size}x{size}"

    assert client.get("/assets/v21/shell.html").status_code == 404
    assert client.get("/assets/v21/worker.js").status_code == 404
    assert client.get("/assets/v10/shell.css").status_code == 404


def test_project_footer_preserves_version_attribution_and_repository(settings):
    response = Client().get("/sign-in/", secure=True)
    assert response.status_code == 200
    assert f"v{settings.APP_VERSION}".encode() in response.content
    assert "by Roberto Ribes © 2026".encode() in response.content
    link = (
        b'<a href="https://github.com/eXPerience83/shift-manager" '
        b'target="_blank" rel="noopener noreferrer">GitHub</a>'
    )
    assert link in response.content


def test_language_switch_uses_post_csrf_and_renders_spanish(settings):
    client = Client(enforce_csrf_checks=True)
    response = client.get("/sign-in/", secure=True)
    assert b"Staff sign-in" in response.content
    assert settings.APP_VERSION.encode() in response.content
    csrf = client.cookies["csrftoken"].value
    assert client.get("/language/?language=es", secure=True).status_code == 405
    assert client.post("/language/", {"language": "es"}, secure=True).status_code == 403
    response = client.post(
        "/language/",
        {"language": "es", "next": "/sign-in/", "csrfmiddlewaretoken": csrf},
        secure=True,
        headers={"Origin": "https://testserver"},
    )
    assert response.url == "/sign-in/"
    assert response.cookies[settings.LANGUAGE_COOKIE_NAME]["secure"]
    response = client.get(response.url, secure=True)
    assert response.headers["Content-Language"] == "es"
    assert b'<html lang="es"' in response.content
    assert b"Iniciar sesi\xc3\xb3n" in response.content
    assert "Predeterminada de la organización".encode() in response.content
    assert "no-store" in response.headers["Cache-Control"]
