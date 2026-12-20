"""Determine whether the private CI policy permits the documentation-only path."""

import json
from datetime import UTC, datetime
from pathlib import Path

from scripts.check_image_audit import POLICY, reviewed_keys


def current_policy(path: Path, now: datetime) -> bool:
    try:
        policy = json.loads(path.read_text(encoding="utf-8"))
        os_metadata = policy["os"]
        if not (
            isinstance(policy["architecture"], str)
            and policy["architecture"]
            and isinstance(os_metadata, dict)
            and all(isinstance(os_metadata[k], str) and os_metadata[k] for k in ("Family", "Name"))
            and now.tzinfo is not None
        ):
            return False
        return bool(reviewed_keys(policy, now.astimezone(UTC).date()))
    except Exception:  # noqa: BLE001 -- invalid or unavailable policy must select full validation
        return False


if __name__ == "__main__":
    raise SystemExit(0 if current_policy(POLICY, datetime.now(UTC)) else 1)
