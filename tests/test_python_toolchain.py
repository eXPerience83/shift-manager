"""Require the five managed Python runtime references to agree."""

import re
from pathlib import Path


def test_python_patch_and_image_pins_match():
    root = Path(__file__).resolve().parents[1]
    image_pattern = r"python:(\d+\.\d+\.\d+)-slim-trixie@(sha256:[a-f0-9]{64})"
    base = re.findall(
        rf"^FROM {image_pattern} AS base$", (root / "Dockerfile").read_text(), re.MULTILINE
    )
    workflows = root / ".github" / "workflows"
    sandbox = re.findall(rf'image="{image_pattern}"', (workflows / "sast.yml").read_text())
    assert len(base) == 1 and base == sandbox, "Update the app and SAST Python image pins together"
    expected_version, _ = base[0]
    for name in ("ci.yml", "dependency-license-evidence.yml", "python-audit.yml"):
        versions = re.findall(r'python-version: "(\d+\.\d+\.\d+)"', (workflows / name).read_text())
        assert versions == [expected_version], f"Align {name} with the app Python patch"
