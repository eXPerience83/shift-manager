"""Negative cases for the exact dependency admission gate."""

import copy
import json
import tomllib
import unittest
from pathlib import Path

from scripts.check_dependency_licenses import check_lock

ROOT = Path(__file__).resolve().parents[1]


class DependencyLicenseTests(unittest.TestCase):
    def setUp(self):
        self.lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        self.policy = json.loads(
            (ROOT / "docs/dependency-licenses.json").read_text(encoding="utf-8")
        )

    def test_reviewed_graph(self):
        _, runtime, dev = check_lock(self.lock, self.policy)
        self.assertIn("psycopg", runtime)
        self.assertNotIn("ruff", runtime)
        self.assertIn("ruff", dev)
        self.assertNotIn("tzdata", runtime)
        self.assertNotIn("colorama", dev)

    def test_unreviewed_version(self):
        lock = copy.deepcopy(self.lock)
        next(p for p in lock["package"] if p["name"] == "django")["version"] = "0.0.1"
        with self.assertRaisesRegex(ValueError, "Unreviewed version"):
            check_lock(lock, self.policy)

    def test_unknown_license(self):
        policy = copy.deepcopy(self.policy)
        next(p for p in policy["packages"] if p["name"] == "django")["license"] = "Unknown"
        with self.assertRaisesRegex(ValueError, "License denied"):
            check_lock(self.lock, policy)

    def test_missing_review(self):
        policy = copy.deepcopy(self.policy)
        policy["packages"] = [p for p in policy["packages"] if p["name"] != "ruff"]
        with self.assertRaisesRegex(ValueError, "Unreviewed or stale package"):
            check_lock(self.lock, policy)
