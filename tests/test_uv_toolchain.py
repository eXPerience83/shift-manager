"""Check the exact uv toolchain pins before the container build."""

import re
import tomllib
from pathlib import Path


def test_uv_builder_matches_project_toolchain():
    root = Path(__file__).resolve().parents[1]
    with (root / "pyproject.toml").open("rb") as project:
        required = tomllib.load(project)["tool"]["uv"]["required-version"]
    images = re.findall(
        r"^COPY --from=ghcr\.io/astral-sh/uv:(\d+\.\d+\.\d+)@sha256:[a-f0-9]{64} ",
        (root / "Dockerfile").read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    assert len(images) == 1, "Expected exactly one digest-pinned uv builder image"
    assert required == f"=={images[0]}", "Update both uv pins together"
