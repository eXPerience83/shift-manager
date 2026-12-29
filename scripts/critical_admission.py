"""An explicit, expiring owner decision for one exact set of scanned images."""

import hashlib
import http.client
import json
import re
from datetime import datetime

OWNER = "eXPerience83"
OWNER_ID = 16572400
DECISION = re.compile(
    r"Accept CRITICAL ([0-9a-f]{64}) until (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z) because (.{1,400})"
)


def fingerprint(scope):
    return hashlib.sha256(
        json.dumps(scope, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def decision(comment, digest, now, *, after=None):
    """Match the original, unedited owner comment and use UTC with an exclusive expiry."""
    user = comment["user"]
    match = DECISION.fullmatch(comment["body"])
    if (
        not isinstance(user, dict)
        or user.get("id") != OWNER_ID
        or user.get("login") != OWNER
        or user.get("type") != "User"
        or comment.get("author_association") != "OWNER"
        or not match
        or match[1] != digest
        or not match[3].strip()
        or comment["created_at"] != comment["updated_at"]
    ):
        raise ValueError("An exact, justified owner decision is required")
    created = datetime.fromisoformat(comment["created_at"])
    expires = datetime.fromisoformat(match[2])
    if not created <= now < expires or (after is not None and created < after):
        raise ValueError("The decision is stale, premature or expired")
    return expires


def read_comments(repository, suffix):
    """Read only from the fixed repository. Never execute text from an issue."""
    connection = http.client.HTTPSConnection("api.github.com", timeout=15)
    try:
        connection.request(
            "GET",
            f"/repos/{repository}/issues/{suffix}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "image-admission"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Owner decision unavailable")
        raw = response.read(4 * 1024**2 + 1)
    finally:
        connection.close()
    if len(raw) > 4 * 1024**2:
        raise ValueError("Oversized decision response")
    return json.loads(raw)
