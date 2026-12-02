"""Verify the shell's public routes and explicit cache boundary."""

import json

from django.test import Client


def test_shell_and_worker_require_revalidation_without_storage():
    client = Client()
    home = client.get("/")
    assert home.status_code == 200
    assert b'<link rel="manifest" href="/manifest.webmanifest">' in home.content
    assert "no-store" in home.headers["Cache-Control"]

    worker = client.get("/service-worker.js")
    assert worker.status_code == 200
    assert worker.headers["Content-Type"] == "text/javascript"
    assert "no-store" in worker.headers["Cache-Control"]
    assert client.post("/service-worker.js").status_code == 405


def test_manifest_icons_and_public_asset_allowlist():
    client = Client()
    shell = client.get("/")
    worker = client.get("/service-worker.js")
    shell_content = b"".join(shell.streaming_content)
    worker_content = b"".join(worker.streaming_content)
    manifest = client.get("/manifest.webmanifest")
    assert manifest.headers["Content-Type"] == "application/manifest+json"

    data = json.loads(b"".join(manifest.streaming_content))
    assert data["start_url"] == "/"
    assert data["display"] == "standalone"
    assert [icon["src"] for icon in data["icons"]] == [
        "/assets/v3/icon-192.png",
        "/assets/v3/icon-512.png",
    ]
    for asset in (
        "/assets/v3/shell.css",
        "/assets/v3/shell.js",
        "/assets/v3/icon-192.png",
        "/assets/v3/icon-512.png",
    ):
        assert asset.encode() in worker_content
    assert b'const version = prefix + "v3";' in worker_content
    for asset in ("/assets/v3/shell.css", "/assets/v3/shell.js", "/assets/v3/icon-192.png"):
        assert asset.encode() in shell_content

    for icon in data["icons"]:
        response = client.get(icon["src"])
        assert response.status_code == 200
        assert response.headers["Content-Type"] == "image/png"
        assert "immutable" in response.headers["Cache-Control"]
        png = b"".join(response.streaming_content)
        size = int.from_bytes(png[16:20])
        assert icon["sizes"] == f"{size}x{size}"

    assert client.get("/assets/v3/shell.html").status_code == 404
    assert client.get("/assets/v3/worker.js").status_code == 404
    assert client.get("/assets/v2/shell.css").status_code == 404
