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
    license_metadata,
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

    def test_missing_runtime_baseline_blocks_refresh(self):
        lock = copy.deepcopy(self.lock)
        next(p for p in lock["package"] if p["name"] == "django")["version"] = "0.0.1"
        policy = copy.deepcopy(self.policy)
        next(p for p in policy["packages"] if p["name"] == "django").pop("notice_sha256", None)
        with self.assertRaisesRegex(ValueError, "Invalid notice baseline"):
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
            if name == "cryptography":
                entry["notice_sha256"] = dict.fromkeys(entry["metadata"]["files"], "a" * 64)
            next(p for p in lock["package"] if p["name"] == name)["version"] = "999.0.0"
        inventory = candidate_inventory(lock, policy)
        for name in ("cryptography", "packaging"):
            entry = next(p for p in inventory["packages"] if p["name"] == name)
            self.assertEqual(entry["version"], "999.0.0")
            self.assertNotIn("version", next(p for p in policy["packages"] if p["name"] == name))
            self.assertEqual(entry["source"], f"https://pypi.org/project/{name}/999.0.0/")
        self.assertEqual(inventory, candidate_inventory(lock, policy))
        self.assertNotEqual(policy["packages"], inventory["packages"])

    def test_internal_notice_refresh_and_runtime_boundary(self):
        names = ("ruff", "pytest", "iniconfig", "packaging", "pygments")
        _, runtime, dev = check_lock(self.lock, self.policy)
        for name in names:
            with self.subTest(name=name):
                self.assertIn(name, dev)
                self.assertNotIn(name, runtime)
                entry = next(p for p in self.policy["packages"] if p["name"] == name)
                self.assertNotIn("notice_sha256", entry)
                lock = copy.deepcopy(self.lock)
                next(p for p in lock["package"] if p["name"] == name)["version"] = "999.0.0"
                check_lock(lock, self.policy)
                project = next(p for p in lock["package"] if p["name"] == "shift-manager")
                project["dependencies"].append({"name": name})
                with self.assertRaisesRegex(ValueError, "Scope changed"):
                    check_lock(lock, self.policy)

    def test_internal_notice_policy_rejects_historical_refreshes(self):
        entry = next(p for p in self.policy["packages"] if p["name"] == "ruff")
        entry["reviewed_notice_refreshes"] = {"999.0.0": {"LICENSE": "a" * 64}}
        with self.assertRaisesRegex(ValueError, "Obsolete notice policy"):
            check_lock(self.lock, self.policy)

    def test_internal_transitive_promoted_into_runtime_is_rejected(self):
        lock = copy.deepcopy(self.lock)
        django = next(p for p in lock["package"] if p["name"] == "django")
        django["dependencies"].append({"name": "ruff"})
        with self.assertRaisesRegex(ValueError, "Scope changed: ruff"):
            check_lock(lock, self.policy)

    def test_internal_marker_cannot_relax_runtime_or_exceptions(self):
        for name in ("django", "psycopg"):
            with self.subTest(name=name):
                policy = copy.deepcopy(self.policy)
                entry = next(p for p in policy["packages"] if p["name"] == name)
                entry.pop("notice_sha256", None)
                entry["notice_review"] = "pr-evidence"
                with self.assertRaisesRegex(ValueError, "Invalid notice baseline"):
                    check_lock(self.lock, policy)

    def test_exception_and_legacy_versions_remain_pinned(self):
        for name in ("psycopg", "sqlparse", "tzdata"):
            with self.subTest(name=name):
                lock = copy.deepcopy(self.lock)
                next(p for p in lock["package"] if p["name"] == name)["version"] = "999.0.0"
                with self.assertRaisesRegex(ValueError, "Unreviewed version"):
                    check_lock(lock, self.policy)

    def test_psycopg_only_selects_the_locked_reviewed_wheel(self):
        entry = next(p for p in self.policy["packages"] if p["name"] == "psycopg")
        package = next(p for p in self.lock["package"] if p["name"] == "psycopg")
        wheels = entry["exception"]["wheels"]
        for version, wheel in wheels.items():
            with self.subTest(version=version):
                package.update(version=version, wheels=[wheel.copy()])
                selected = check_lock(self.lock, self.policy)[0]["psycopg"]
                self.assertEqual(selected["version"], version)
                self.assertEqual(selected["exception"]["wheel"], wheel)
                self.assertEqual(selected["source"], f"https://pypi.org/project/psycopg/{version}/")
                self.assertEqual(selected["notice_sha256"], entry["notice_sha256"])
        del wheels[package["version"]]
        with self.assertRaisesRegex(ValueError, "Unreviewed version"):
            check_lock(self.lock, self.policy)

    def test_psycopg_rejects_changed_wheels_and_extras(self):
        package = next(p for p in self.lock["package"] if p["name"] == "psycopg")
        wheel = package["wheels"][0]
        for altered in (
            [{**wheel, "hash": "sha256:" + "0" * 64}],
            [{**wheel, "url": wheel["url"].replace("/packages/", "/packages/other/")}],
            [wheel, wheel],
        ):
            with self.subTest(wheels=altered):
                package["wheels"] = altered
                with self.assertRaisesRegex(ValueError, "Unreviewed pure Python wheel"):
                    check_lock(self.lock, self.policy)
        package["wheels"] = [wheel]
        project = next(p for p in self.lock["package"] if p["name"] == "shift-manager")
        for deps, field in (
            (project["dependencies"], "extra"),
            (project["metadata"]["requires-dist"], "extras"),
        ):
            driver = next(d for d in deps if d["name"] == "psycopg")
            for extra in ("c", "binary"):
                driver[field] = [extra]
                with self.assertRaisesRegex(ValueError, "Unreviewed psycopg extras"):
                    check_lock(self.lock, self.policy)
            del driver[field]

    def test_psycopg_requires_private_scope_and_exact_license_evidence(self):
        entry = next(p for p in self.policy["packages"] if p["name"] == "psycopg")
        for change in (
            {"exception": None},
            {"exception": {**entry["exception"], "scope": "production"}},
            {"license": "MIT"},
            {"notice_sha256": {}},
            {"metadata": {**entry["metadata"], "classifiers": ["License :: MIT"]}},
        ):
            with self.subTest(change=change):
                policy = copy.deepcopy(self.policy)
                next(p for p in policy["packages"] if p["name"] == "psycopg").update(change)
                with self.assertRaisesRegex(ValueError, "License denied|Invalid notice baseline"):
                    check_lock(self.lock, policy)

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

    def test_unapproved_wheel_origin_and_invalid_hash(self):
        for field, value, error in (
            ("url", "https://example.invalid/packages/asgiref.whl", "unapproved wheel URL"),
            ("hash", "sha256:invalid", "Invalid wheel hash"),
        ):
            with self.subTest(field=field):
                lock = copy.deepcopy(self.lock)
                package = next(p for p in lock["package"] if p["name"] == "asgiref")
                package["wheels"][0][field] = value
                with self.assertRaisesRegex(ValueError, error):
                    check_lock(lock, self.policy)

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

    def test_internal_installed_notice_is_required_but_not_hash_pinned(self):
        entry = check_lock(self.lock, self.policy)[0]["ruff"]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "ruff.dist-info" / "licenses" / "LICENSE"
            path.parent.mkdir(parents=True)
            m = Message()
            m["Name"] = "ruff"
            m["License-Expression"] = "MIT"
            m["License-File"] = "LICENSE"
            dist = SimpleNamespace(
                metadata=m,
                version=entry["version"],
                files=[path.relative_to(root)],
                locate_file=lambda relative: root / relative,
            )
            for contents in (b"identical notice", b"changed terms requiring human review"):
                path.write_bytes(contents)
                check_installed({"ruff": entry}, {"ruff"}, [dist])
            path.unlink()
            with self.assertRaisesRegex(ValueError, "Missing or ambiguous installed license file"):
                check_installed({"ruff": entry}, {"ruff"}, [dist])

    def test_exact_reviewed_notice_refresh(self):
        entry = next(p for p in self.policy["packages"] if p["name"] == "django")
        base = (ROOT / "third_party/notices/django/6.1.3/AUTHORS").read_bytes()
        candidate = (ROOT / "third_party/notices/django/6.1.4/AUTHORS").read_bytes()
        refreshed = entry["notice_sha256"]
        self.assertNotEqual(hashlib.sha256(base).hexdigest(), refreshed["AUTHORS"])
        self.assertEqual(hashlib.sha256(candidate).hexdigest(), refreshed["AUTHORS"])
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

    def test_invalid_notice_baseline_fails_closed(self):
        entry = next(p for p in self.policy["packages"] if p["name"] == "django")
        for hashes in ({"AUTHORS": "a" * 64}, {**entry["notice_sha256"], "AUTHORS": "invalid"}):
            with self.subTest(hashes=hashes):
                entry["notice_sha256"] = hashes
                with self.assertRaisesRegex(ValueError, "Invalid notice baseline"):
                    check_lock(self.lock, self.policy)

    def test_ordinary_runtime_refreshes_use_only_locked_versions(self):
        for name in ("asgiref", "pyotp"):
            with self.subTest(name=name):
                lock = copy.deepcopy(self.lock)
                next(p for p in lock["package"] if p["name"] == name)["version"] = "999.0.0"
                entry = check_lock(lock, self.policy)[0][name]
                self.assertEqual(entry["version"], "999.0.0")
                self.assertEqual(entry["source"], f"https://pypi.org/project/{name}/999.0.0/")
                self.assertEqual(set(entry["notice_sha256"]), {"LICENSE"})

    def test_asgiref_legacy_metadata_is_narrow(self):
        entry = next(p for p in self.policy["packages"] if p["name"] == "asgiref")
        for change in (
            {"license": None},
            {"license": "BSD"},
            {"expression": "MIT"},
            {"classifiers": ["License :: OSI Approved :: MIT License"]},
            {"files": []},
        ):
            with self.subTest(change=change):
                original = entry["metadata"]
                entry["metadata"] = {**original, **change}
                with self.assertRaisesRegex(ValueError, "Invalid notice baseline"):
                    check_lock(self.lock, self.policy)
                entry["metadata"] = original

    def test_duplicate_license_headers_are_ambiguous(self):
        for field in ("License", "License-Expression"):
            message = Message()
            message[field] = "BSD-3-Clause"
            message[field] = "MIT"
            with self.assertRaisesRegex(ValueError, f"Ambiguous {field}"):
                license_metadata(message)
