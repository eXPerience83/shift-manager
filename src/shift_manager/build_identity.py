"""Read the build identity embedded in the installed application."""

import json
import re
from pathlib import Path

IDENTITY_FILE = Path(__file__).with_name("_build_identity.json")
CHANNELS = {"ci", "edge", "beta", "stable"}


def valid_identity(revision, channel):
    return (
        isinstance(revision, str)
        and re.fullmatch(r"[a-f0-9]{40}", revision) is not None
        and isinstance(channel, str)
        and channel in CHANNELS
    )


def installed_identity(path=IDENTITY_FILE):
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if isinstance(metadata, dict):
        revision, channel = metadata.get("revision"), metadata.get("channel")
        if valid_identity(revision, channel):
            return {"revision": revision, "channel": channel}
    return None
