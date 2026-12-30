"""Keep the three PostgreSQL images on the same tag and immutable index."""

import re
from pathlib import Path


def test_postgres_service_images_match_runtime():
    root = Path(__file__).resolve().parents[1]
    reference = r"(postgres:\d+\.\d+-trixie@sha256:[0-9a-f]{64})"
    runtime = re.findall(
        rf"^FROM {reference}$", (root / "docker/postgres.Dockerfile").read_text(), re.MULTILINE
    )
    assert len(runtime) == 1, "Expected one pinned PostgreSQL runtime image"
    for name in ("ci.yml", "functional-smoke.yml"):
        workflow = (root / ".github/workflows" / name).read_text()
        service = re.findall(rf"^ +image: {reference}$", workflow, re.MULTILINE)
        assert service == runtime, f"Align {name} with docker/postgres.Dockerfile"
