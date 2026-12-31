"""Verify the shell's public routes and explicit cache boundary."""

import json
from pathlib import Path

import pytest
from django.test import Client

from shift_manager import shell as pwa_shell
from shift_manager.accounts.models import InstanceIdentity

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

    shell_script = client.get(f"{pwa_shell.ASSET_BASE}/shell.js")
    assert shell_script.status_code == 200
    script = b"".join(shell_script.streaming_content)
    assert b"countDjangoStrippedCharacters(notes.value)" in script
    assert b"codePoint === 0x85" in script and b"codePoint <= 0x200a" in script
    assert b"notes.value.trim()" not in script and b"codePoint === 0xfeff" not in script


def test_manifest_icons_and_public_asset_allowlist():
    client = Client()
    shell = client.get("/")
    worker = client.get("/service-worker.js")
    asset_base = pwa_shell.ASSET_BASE
    shell_content = shell.content
    worker_content = b"".join(worker.streaming_content)
    manifest = client.get("/manifest.webmanifest")
    assert manifest.headers["Content-Type"] == "application/manifest+json"
    assert "no-store" in manifest.headers["Cache-Control"]

    data = json.loads(b"".join(manifest.streaming_content))
    assert pwa_shell.REVISION_TOKEN not in worker_content
    assert pwa_shell.REVISION_TOKEN not in json.dumps(data).encode()
    assert data["start_url"] == "/"
    assert data["display"] == "standalone"
    assert [icon["src"] for icon in data["icons"]] == [
        f"{asset_base}/icon-192.png",
        f"{asset_base}/icon-512.png",
    ]
    for asset in (
        f"{asset_base}/shell.css",
        f"{asset_base}/shell.js",
        f"{asset_base}/icon-192.png",
        f"{asset_base}/icon-512.png",
    ):
        assert asset.encode() in worker_content
    assert f'const version = prefix + "{pwa_shell.ASSET_REVISION}";'.encode() in worker_content
    for asset in (
        f"{asset_base}/shell.css",
        f"{asset_base}/shell.js",
        f"{asset_base}/icon-192.png",
    ):
        assert asset.encode() in shell_content

    for icon in data["icons"]:
        response = client.get(icon["src"])
        assert response.status_code == 200
        assert response.headers["Content-Type"] == "image/png"
        assert "immutable" in response.headers["Cache-Control"]
        png = b"".join(response.streaming_content)
        assert png == pwa_shell.PACKAGED_ASSETS[icon["src"].rsplit("/", 1)[-1]]
        size = int.from_bytes(png[16:20])
        assert icon["sizes"] == f"{size}x{size}"

    assert client.get(f"{asset_base}/shell.html").status_code == 404
    assert client.get(f"{asset_base}/worker.js").status_code == 404
    assert client.get("/assets/v10/shell.css").status_code == 404
    assert client.get("/assets/v21/shell.css").status_code == 404
    assert client.get("/assets/v22/shell.css").status_code == 404
    assert client.get(f"/assets/{'0' * 64}/shell.css").status_code == 404


def test_manifest_ignores_unadmitted_identity(monkeypatch):
    InstanceIdentity.objects.create(display_name="Archived identity")
    monkeypatch.setattr(pwa_shell, "cutover_current", lambda: False)
    response = Client().get("/manifest.webmanifest")
    assert json.loads(b"".join(response.streaming_content))["name"] == "Shift Manager"


def test_browser_assets_include_the_packaged_license_and_required_notice():
    client = Client()
    root = Path(__file__).resolve().parents[1]
    notice = (root / "NOTICE").read_bytes()
    terms = (root / "LICENSE.md").read_bytes()
    path = f"{pwa_shell.ASSET_BASE}/licenses.txt"
    link = f'<a rel="license" href="{path}">'.encode()
    assert link in client.get("/sign-in/", secure=True).content
    worker = client.get("/service-worker.js")
    script = b"".join(worker.streaming_content)
    assert f'const licenses = "{path}";'.encode() in script
    assert b'<a rel="license" href="${licenses}">' in script

    for url in (
        "/service-worker.js",
        "/manifest.webmanifest",
        *(f"{pwa_shell.ASSET_BASE}/{name}" for name in pwa_shell.PUBLIC_ASSETS),
    ):
        response = client.get(url)
        assert response.status_code == 200
        assert response.headers["Link"] == f'<{path}>; rel="license"'
        assert response.headers["X-Required-Notice"] == notice.decode().strip()
        if url == path:
            assert response.headers["Content-Type"] == "text/plain; charset=utf-8"
            assert b"".join(response.streaming_content) == terms + b"\n" + notice
        response.close()

    assert client.get("/assets/old/licenses.txt").status_code == 404
    assert client.get(f"{pwa_shell.ASSET_BASE}/NOTICE").status_code == 404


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


def test_about_displays_build_identity_or_explicit_fallback(monkeypatch):
    client = Client()
    monkeypatch.setattr(pwa_shell, "BUILD_IDENTITY", None)
    response = client.get("/")
    assert b"Revision and channel are unverified for this build." in response.content
    revision = "a" * 40
    monkeypatch.setattr(pwa_shell, "BUILD_IDENTITY", {"revision": revision, "channel": "ci"})
    response = client.get("/")
    assert f"<code>{revision}</code>".encode() in response.content
    assert b"<dd>ci</dd>" in response.content
    assert b"unverified" not in response.content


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
    assert "Versión instalada".encode() in response.content
    assert "no-store" in response.headers["Cache-Control"]


def test_asset_revision_changes_with_each_packaged_input(tmp_path):
    for name in pwa_shell.REVISION_INPUTS:
        (tmp_path / name).write_bytes((pwa_shell.ASSETS / name).read_bytes())
    original = pwa_shell.asset_revision(pwa_shell.load_assets(tmp_path))
    assert original == pwa_shell.ASSET_REVISION
    assert len(original) == 64
    assets = pwa_shell.load_assets(tmp_path)
    assets["licenses.txt"] += b"changed"
    assert pwa_shell.asset_revision(assets) != original
    for name in pwa_shell.REVISION_INPUTS:
        path = tmp_path / name
        content = path.read_bytes()
        path.write_bytes(content + b"changed")
        assert pwa_shell.asset_revision(pwa_shell.load_assets(tmp_path)) != original
        path.write_bytes(content)
        assert pwa_shell.asset_revision(pwa_shell.load_assets(tmp_path)) == original
