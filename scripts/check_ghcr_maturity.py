#!/usr/bin/env python3
"""Check review-time maturity for the two GHCR update sources in issue #3."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode

PACKAGES = ("astral-sh/uv", "renovatebot/renovate")
ACCEPT = ", ".join(
    (
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)


def github_api(path):
    # Fixed read-only command using the reviewer's existing GitHub CLI authentication.
    result = subprocess.run(  # noqa: S603
        ["gh", "api", "--hostname", "github.com", path],  # noqa: S607
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        timeout=30,
    )
    return json.loads(result.stdout)


def maturity_deadline(package_version, release, version, now):
    if (
        release.get("tag_name") != version
        or release.get("draft") is not False
        or release.get("prerelease") is not False
    ):
        raise ValueError(f"No stable upstream GitHub release matches {version}")
    tags = package_version["metadata"]["container"]["tags"]
    if not isinstance(tags, list) or version not in tags:
        raise ValueError(f"GitHub Packages does not associate the digest with tag {version}")

    timestamps = [
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        for value in (
            release["published_at"],
            package_version["created_at"],
            package_version["updated_at"],
        )
    ]
    if any(timestamp > now for timestamp in timestamps):
        raise ValueError("Upstream timestamp is in the future")
    return max(timestamps) + timedelta(hours=72)


def ghcr_tag_digest(image, version):
    query = urlencode({"service": "ghcr.io", "scope": f"repository:{image}:pull"})
    connection = HTTPSConnection("ghcr.io", timeout=15)
    try:
        connection.request("GET", f"/token?{query}")
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"GHCR token request returned HTTP {response.status}")
            token = json.loads(response.read(64 * 1024))["token"]

        connection.request(
            "GET",
            f"/v2/{image}/manifests/{version}",
            headers={"Accept": ACCEPT, "Authorization": f"Bearer {token}"},
        )
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"GHCR manifest request returned HTTP {response.status}")
            manifest = response.read(4 * 1024 * 1024 + 1)
            if len(manifest) > 4 * 1024 * 1024:
                raise ValueError("GHCR manifest exceeds the supported size")
            digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
            if response.getheader("Docker-Content-Digest") != digest:
                raise ValueError("GHCR manifest digest does not match the served content")
            return digest
    finally:
        connection.close()


def check(image, version, digest):
    owner, package = image.split("/")
    path = f"orgs/{owner}/packages/container/{package}"
    metadata = github_api(path)
    if metadata["visibility"] != "public" or metadata["repository"]["full_name"] != image:
        raise ValueError(
            "GitHub Packages does not link the public image to the expected repository"
        )

    for page in range(1, 11):
        versions = github_api(f"{path}/versions?per_page=100&page={page}")
        record = next((item for item in versions if item.get("name") == digest), None)
        if record or len(versions) < 100:
            break
    if not record:
        raise ValueError("Digest absent from the first 1,000 GitHub Packages version records")

    release = github_api(f"repos/{image}/releases/tags/{version}")
    now = datetime.now(UTC)
    deadline = maturity_deadline(record, release, version, now)
    if ghcr_tag_digest(image, version) != digest:
        raise ValueError(f"GHCR currently serves a different digest for {version}")

    print(f"ghcr.io/{image}:{version}@{digest} · checked {now.isoformat()}")
    print(
        f"GitHub release {release['published_at']} · package version {record['id']} "
        f"created {record['created_at']}, updated {record['updated_at']}"
    )
    print(f"Earliest eligibility: {deadline.isoformat()}")
    return now >= deadline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", choices=PACKAGES, help="GHCR image name without the registry")
    parser.add_argument("version", help="Exact stable tag")
    parser.add_argument("digest", help="Pinned top-level manifest digest")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.version) or not re.fullmatch(
        r"sha256:[0-9a-f]{64}", args.digest
    ):
        parser.error("Expected a stable version and a lowercase SHA-256 digest")
    try:
        if check(args.image, args.version, args.digest):
            return 0
        print("BLOCKED: artifact has not matured for 72 hours", file=sys.stderr)
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        HTTPException,
        subprocess.SubprocessError,
    ) as error:
        print(
            f"BLOCKED: artifact evidence could not be verified ({type(error).__name__}): {error}",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
