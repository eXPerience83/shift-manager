"""Negative cases for the exact dependency admission gate."""

import copy
import hashlib
import json
import tomllib
import unittest
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from scripts.check_dependency_licenses import (
    candidate_inventory,
    check_installed,
    check_lock,
    notice_hashes_for_version,
)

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
        policy = copy.deepcopy(self.policy)
        next(p for p in policy["packages"] if p["name"] == "django").pop("notice_sha256", None)
        with self.assertRaisesRegex(ValueError, "Unreviewed version"):
            check_lock(lock, policy)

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

    def test_known_spdx_refresh_and_transitive_inventory(self):
        lock = copy.deepcopy(self.lock)
        policy = copy.deepcopy(self.policy)
        for name in ("cryptography", "packaging"):
            entry = next(p for p in policy["packages"] if p["name"] == name)
            entry["notice_sha256"] = dict.fromkeys(entry["metadata"]["files"], "a" * 64)
            next(p for p in lock["package"] if p["name"] == name)["version"] = "999.0.0"
        inventory = candidate_inventory(lock, policy)
        for name in ("cryptography", "packaging"):
            entry = next(p for p in inventory["packages"] if p["name"] == name)
            self.assertEqual(entry["version"], "999.0.0")
            self.assertNotEqual(entry["reviewed_version"], entry["version"])
            self.assertEqual(entry["source"], f"https://pypi.org/project/{name}/999.0.0/")
        self.assertEqual(inventory, candidate_inventory(lock, policy))
        self.assertNotEqual(policy["packages"], inventory["packages"])

    def test_exception_and_legacy_versions_remain_pinned(self):
        for name in ("psycopg", "sqlparse", "tzdata"):
            with self.subTest(name=name):
                lock = copy.deepcopy(self.lock)
                next(p for p in lock["package"] if p["name"] == name)["version"] = "999.0.0"
                with self.assertRaisesRegex(ValueError, "Unreviewed version"):
                    check_lock(lock, self.policy)

    def test_unreviewed_registry_and_scope(self):
        lock = copy.deepcopy(self.lock)
        next(p for p in lock["package"] if p["name"] == "django")["source"] = {
            "registry": "https://example.invalid/simple"
        }
        with self.assertRaisesRegex(ValueError, "Unreviewed source"):
            check_lock(lock, self.policy)
        policy = copy.deepcopy(self.policy)
        next(p for p in policy["packages"] if p["name"] == "django")["scope"] = "dev"
        with self.assertRaisesRegex(ValueError, "Scope changed"):
            check_lock(self.lock, policy)

    def test_installed_refresh_requires_exact_metadata_and_notice_bytes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "example-2.dist-info" / "licenses" / "LICENSE"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"synthetic reviewed notice")
            m = Message()
            m["Name"] = "example"
            m["License-Expression"] = "MIT"
            m["License-File"] = "LICENSE"
            dist = SimpleNamespace(
                metadata=m,
                version="2",
                files=[path.relative_to(root)],
                locate_file=lambda relative: root / relative,
            )
            entry = {
                "version": "2",
                "metadata": {
                    "expression": "MIT",
                    "license": None,
                    "classifiers": [],
                    "files": ["LICENSE"],
                },
                "notice_sha256": {"LICENSE": hashlib.sha256(path.read_bytes()).hexdigest()},
            }
            reviewed = {"example": entry}
            self.assertEqual(
                check_installed(reviewed, {"example"}, [dist])["example"]["version"], "2"
            )
            path.write_bytes(b"changed terms")
            with self.assertRaisesRegex(ValueError, "notice content differs"):
                check_installed(reviewed, {"example"}, [dist])
            path.unlink()
            with self.assertRaisesRegex(ValueError, "Missing or ambiguous installed license file"):
                check_installed(reviewed, {"example"}, [dist])
            m.replace_header("License-Expression", "GPL-3.0-only")
            with self.assertRaisesRegex(ValueError, "metadata differs"):
                check_installed(reviewed, {"example"}, [dist])

    def test_dev_notice_drift_is_reported_not_approved(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "example-2.dist-info" / "licenses" / "LICENSE"
            path.parent.mkdir(parents=True)
            original = b"reviewed notice"
            path.write_bytes(b"changed notice requires human review")
            m = Message()
            m["Name"] = "example"
            m["License-Expression"] = "MIT"
            m["License-File"] = "LICENSE"
            dist = SimpleNamespace(
                metadata=m,
                version="2",
                files=[path.relative_to(root)],
                locate_file=lambda relative: root / relative,
            )
            entry = {
                "scope": "dev",
                "license": "MIT",
                "version": "2",
                "reviewed_version": "1",
                "metadata": {
                    "expression": "MIT",
                    "license": None,
                    "classifiers": [],
                    "files": ["LICENSE"],
                },
                "notice_sha256": {"LICENSE": hashlib.sha256(original).hexdigest()},
            }
            result = check_installed({"example": entry}, {"example"}, [dist])["example"]
            self.assertTrue(result["notice_review_required"])
            self.assertEqual(
                result["notice_sha256"]["LICENSE"], hashlib.sha256(path.read_bytes()).hexdigest()
            )
            for strict in (
                {**entry, "scope": "runtime"},
                {**entry, "reviewed_version": "2"},
                {**entry, "reviewed_notice_refreshes": {"2": entry["notice_sha256"]}},
                {**entry, "legacy_evidence": "legacy"},
                {**entry, "exception": "version-specific exception"},
            ):
                with self.subTest(entry=strict):
                    with self.assertRaisesRegex(ValueError, "notice content differs"):
                        check_installed({"example": strict}, {"example"}, [dist])
            path.write_bytes(original)
            result = check_installed({"example": entry}, {"example"}, [dist])["example"]
            self.assertNotIn("notice_review_required", result)
            m.replace_header("License-Expression", "GPL-3.0-only")
            with self.assertRaisesRegex(ValueError, "metadata differs"):
                check_installed({"example": entry}, {"example"}, [dist])
            m.replace_header("License-Expression", "MIT")
            path.unlink()
            with self.assertRaisesRegex(ValueError, "Missing or ambiguous installed license file"):
                check_installed({"example": entry}, {"example"}, [dist])

    def test_exact_reviewed_notice_refresh(self):
        entry = next(p for p in self.policy["packages"] if p["name"] == "django")
        base = (ROOT / "third_party/notices/django/6.1.3/AUTHORS").read_bytes()
        candidate = (ROOT / "third_party/notices/django/6.1.4/AUTHORS").read_bytes()
        baseline = entry["reviewed_notice_refreshes"]["6.1.3"]
        refreshed = entry["notice_sha256"]
        self.assertEqual(hashlib.sha256(base).hexdigest(), baseline["AUTHORS"])
        self.assertEqual(hashlib.sha256(candidate).hexdigest(), refreshed["AUTHORS"])
        self.assertEqual(notice_hashes_for_version(entry, "6.1.3"), baseline)
        self.assertEqual(notice_hashes_for_version(entry, "6.1.4"), refreshed)
        self.assertEqual(notice_hashes_for_version(entry, "6.1.5"), refreshed)

        lock = copy.deepcopy(self.lock)
        next(p for p in lock["package"] if p["name"] == "django")["version"] = "6.1.4"
        reviewed, _, _ = check_lock(lock, self.policy)
        self.assertEqual(reviewed["django"]["notice_sha256"], refreshed)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "django-6.1.4.dist-info" / "licenses" / "AUTHORS"
            path.parent.mkdir(parents=True)
            path.write_bytes(candidate)
            m = Message()
            m["Name"] = "django"
            m["License-Expression"] = "BSD-3-Clause"
            m["License-File"] = "AUTHORS"
            dist = SimpleNamespace(
                metadata=m,
                version="6.1.4",
                files=[path.relative_to(root)],
                locate_file=lambda relative: root / relative,
            )
            # Isolate the installed notice comparison. The production graph also
            # requires the unchanged LICENSE and LICENSE.python metadata/hashes.
            reviewed = {
                "django": {
                    "version": "6.1.4",
                    "metadata": {**entry["metadata"], "files": ["AUTHORS"]},
                    "notice_sha256": {"AUTHORS": refreshed["AUTHORS"]},
                }
            }
            check_installed(reviewed, {"django"}, [dist])
            for changed in (
                base,
                candidate.replace(
                    b"    <Please alphabetize new entries>\n",
                    b"    All rights reserved. Commercial use prohibited. <terms@example.invalid>\n"
                    b"    <Please alphabetize new entries>\n",
                ),
                candidate + b"Additional legal terms\n",
            ):
                with self.subTest(digest=hashlib.sha256(changed).hexdigest()):
                    path.write_bytes(changed)
                    with self.assertRaisesRegex(ValueError, "notice content differs"):
                        check_installed(reviewed, {"django"}, [dist])

    def test_invalid_notice_refresh_policy_fails_closed(self):
        entry = next(p for p in self.policy["packages"] if p["name"] == "django")
        for version, hashes in (
            ("6.1.4", entry["notice_sha256"]),
            ("6.1.3", {"AUTHORS": "a" * 64}),
            ("6.1.3", {**entry["notice_sha256"], "AUTHORS": "invalid"}),
        ):
            with self.subTest(version=version, hashes=hashes):
                invalid = {**entry, "reviewed_notice_refreshes": {version: hashes}}
                with self.assertRaisesRegex(ValueError, "Invalid version-scoped notice refresh"):
                    notice_hashes_for_version(invalid, "6.1.4")
