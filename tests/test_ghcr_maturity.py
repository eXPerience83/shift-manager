from datetime import UTC, datetime

import pytest

from scripts import check_ghcr_maturity as maturity

VERSION = "1.2.3"
DIGEST = "sha256:" + "a" * 64
NOW = datetime(2026, 12, 12, 12, tzinfo=UTC)


@pytest.fixture
def upstream(monkeypatch):
    package_version = {
        "id": 1,
        "name": DIGEST,
        "created_at": "2026-12-09T10:00:00Z",
        "updated_at": "2026-12-09T11:00:00Z",
        "metadata": {"container": {"tags": [VERSION]}},
    }
    release = {
        "tag_name": VERSION,
        "published_at": "2026-12-09T12:00:00Z",
        "draft": False,
        "prerelease": False,
    }
    api_responses = {
        "orgs/astral-sh/packages/container/uv": {
            "visibility": "public",
            "repository": {"full_name": "astral-sh/uv"},
        },
        "orgs/astral-sh/packages/container/uv/versions?per_page=100&page=1": [package_version],
        f"repos/astral-sh/uv/releases/tags/{VERSION}": release,
    }

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(maturity, "datetime", Clock)
    monkeypatch.setattr(maturity, "github_api", api_responses.__getitem__)
    monkeypatch.setattr(maturity, "ghcr_tag_digest", lambda *args: DIGEST)
    return package_version, release


def test_exactly_72_hours_is_eligible(upstream):
    assert maturity.check("astral-sh/uv", VERSION, DIGEST)


@pytest.mark.parametrize("timestamp", ["created_at", "updated_at"])
def test_newer_registry_evidence_blocks_old_release(upstream, timestamp):
    package_version, _ = upstream
    package_version[timestamp] = "2026-12-09T12:00:01Z"
    assert not maturity.check("astral-sh/uv", VERSION, DIGEST)


def test_missing_timestamp_fails_closed(upstream):
    _, release = upstream
    del release["published_at"]
    with pytest.raises(KeyError):
        maturity.check("astral-sh/uv", VERSION, DIGEST)


def test_registry_retag_rejects_mature_digest(upstream, monkeypatch):
    monkeypatch.setattr(maturity, "ghcr_tag_digest", lambda *args: "sha256:" + "b" * 64)
    with pytest.raises(ValueError, match="different digest"):
        maturity.check("astral-sh/uv", VERSION, DIGEST)


@pytest.mark.parametrize("tags", [[], VERSION])
def test_stale_or_malformed_package_tag_rejects_mature_digest(upstream, tags):
    package_version, _ = upstream
    package_version["metadata"]["container"]["tags"] = tags
    with pytest.raises(ValueError, match="does not associate"):
        maturity.check("astral-sh/uv", VERSION, DIGEST)
