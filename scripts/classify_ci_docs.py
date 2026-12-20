"""Conservative PR-only selector; run the version from the trusted base."""

import os
import re
import subprocess

ELIGIBLE = {
    f"docs/{name}.md".encode()
    for name in ("USER_GUIDE", "ADMIN_GUIDE", "ROADMAP", "UI_UX", "HANDOFF")
}


def classify(event, base, head):
    if event != "pull_request" or not all(
        re.fullmatch(r"[0-9a-f]{40}", x or "") for x in (base, head)
    ):
        return "full"
    try:

        def git(*args):
            return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)  # noqa: S603, S607 -- fixed Git commands and validated SHAs

        if git("rev-parse", "HEAD").strip().decode() != head:
            return "full"
        subprocess.run(  # noqa: S603 -- arguments are validated SHAs
            ["git", "merge-base", "--is-ancestor", base, head],  # noqa: S607 -- Git on PATH
            check=True,
            stderr=subprocess.DEVNULL,
        )
        raw = git("diff", "--raw", "-z", "--no-renames", "--no-abbrev", base, head, "--")
        parts = raw.split(b"\0")
        if not raw or parts[-1] != b"" or len(parts) % 2 != 1:
            return "full"
        for meta, path in zip(parts[0:-1:2], parts[1:-1:2], strict=True):
            fields = meta.split()
            if (
                len(fields) != 5
                or fields[0] != b":100644"
                or fields[1] != b"100644"
                or not all(re.fullmatch(rb"[0-9a-f]{40}", oid) for oid in fields[2:4])
                or fields[4] != b"M"
                or path not in ELIGIBLE
            ):
                return "full"
        return "light"
    except Exception:  # noqa: BLE001 -- uncertainty must select full validation
        return "full"


if __name__ == "__main__":
    print(classify(os.getenv("GITHUB_EVENT_NAME"), os.getenv("BASE_SHA"), os.getenv("HEAD_SHA")))
