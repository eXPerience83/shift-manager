"""Ensure private exceptions cannot silently become release approval."""

import copy
import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.check_image_audit import classify, main, reviewed_keys, validate_sbom


class ImageAuditTests(unittest.TestCase):
    def setUp(self):
        self.policy = {
            "scope": "private-synthetic-ci",
            "approved_on": "2026-11-30",
            "expires_on": "2026-12-30",
            "os": {"Family": "debian", "Name": "13.8"},
            "architecture": "amd64",
            "entries": [
                {
                    "id": "CVE-2099-1234",
                    "rationale": "Synthetic fixture",
                    "reference": "https://example.invalid",
                    "matches": [
                        {
                            "service": "db",
                            "severity": "HIGH",
                            "package": "fixture",
                            "version": "1",
                        }
                    ],
                }
            ],
        }
        self.vuln = {
            "VulnerabilityID": "CVE-2099-1234",
            "PkgName": "fixture",
            "InstalledVersion": "1",
            "Severity": "HIGH",
            "DataSource": {"ID": "debian"},
        }
        self.report = {
            "Metadata": {
                "OS": self.policy["os"],
                "ImageConfig": {"architecture": "amd64"},
            },
            "Results": [
                {
                    "Class": "os-pkgs",
                    "Type": "debian",
                    "Vulnerabilities": [self.vuln],
                }
            ],
        }
        self.keys = reviewed_keys(self.policy, date(2026, 12, 1))

    def test_exact_private_only(self):
        _, deferred, blocked = classify("db", self.report, self.policy, self.keys)
        self.assertEqual(len(deferred), 1)
        self.assertFalse(blocked)
        _, deferred, blocked = classify("db", self.report, None, set())
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)

    def test_new_fixed_changed_or_escalated(self):
        for field, value in (
            ("VulnerabilityID", "CVE-2099-9999"),
            ("FixedVersion", "2"),
            ("InstalledVersion", "2"),
            ("Severity", "CRITICAL"),
            ("PkgName", "other"),
            ("DataSource", {"ID": "other"}),
        ):
            with self.subTest(field=field):
                report = copy.deepcopy(self.report)
                report["Results"][0]["Vulnerabilities"][0][field] = value
                _, deferred, blocked = classify("db", report, self.policy, self.keys)
                self.assertFalse(deferred)
                self.assertEqual(len(blocked), 1)

    def test_wrong_service_and_platform(self):
        _, deferred, blocked = classify("app", self.report, self.policy, self.keys)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)
        self.report["Metadata"]["ImageConfig"]["architecture"] = "arm64"
        _, deferred, blocked = classify("db", self.report, self.policy, self.keys)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)

    def test_expiry(self):
        keys = reviewed_keys(self.policy, date(2026, 12, 30))
        self.assertFalse(keys)
        _, deferred, blocked = classify("db", self.report, self.policy, keys)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)

    def test_invalid_policy(self):
        self.policy["expires_on"] = "2027-01-30"
        with self.assertRaises(ValueError):
            reviewed_keys(self.policy, date(2026, 12, 1))

    def test_missing_os_coverage(self):
        self.report["Results"] = []
        with self.assertRaises(ValueError):
            classify("db", self.report, self.policy, self.keys)

    def test_malformed_vulnerability_data(self):
        for field, value in (("Vulnerabilities", False), ("Vulnerabilities", None)):
            with self.subTest(field=field, value=value):
                report = copy.deepcopy(self.report)
                report["Results"][0][field] = value
                with self.assertRaises(ValueError):
                    classify("db", report, self.policy, self.keys)
        for fixed in (False, None, 0, []):
            with self.subTest(fixed=fixed):
                report = copy.deepcopy(self.report)
                report["Results"][0]["Vulnerabilities"][0]["FixedVersion"] = fixed
                with self.assertRaises(ValueError):
                    classify("db", report, self.policy, self.keys)
        report = copy.deepcopy(self.report)
        del report["Results"][0]["Vulnerabilities"]
        _, deferred, blocked = classify("db", report, self.policy, self.keys)
        self.assertFalse(deferred or blocked)

    @staticmethod
    def sbom(names):
        return {
            "spdxVersion": "SPDX-2.3",
            "dataLicense": "CC0-1.0",
            "SPDXID": "SPDXRef-DOCUMENT",
            "name": "synthetic",
            "documentNamespace": "https://example.invalid/synthetic",
            "creationInfo": {
                "creators": ["Tool: synthetic"],
                "created": "2026-11-30T00:00:00Z",
            },
            "packages": [
                {"name": name, "SPDXID": f"SPDXRef-{i}", "downloadLocation": "NONE"}
                for i, name in enumerate(names)
            ],
        }

    def test_invalid_sbom(self):
        with self.assertRaises((KeyError, ValueError)):
            validate_sbom("db", {"spdxVersion": "SPDX-2.3", "packages": [{"name": "fixture"}]})
        sbom = self.sbom(["fixture", "another"])
        sbom["packages"][1]["SPDXID"] = sbom["packages"][0]["SPDXID"]
        with self.assertRaises(ValueError):
            validate_sbom("db", sbom)

    def test_cli_private_and_strict_exit(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            policy_path = root / "policy.json"
            policy_path.write_text(json.dumps(self.policy))
            app_report = copy.deepcopy(self.report)
            del app_report["Results"][0]["Vulnerabilities"]
            for service, report, names in (
                ("app", app_report, ["django", "asgiref", "gunicorn", "psycopg", "sqlparse", "libpq5"]),
                ("db", self.report, ["fixture"]),
            ):
                (root / f"{service}-audit.json").write_text(json.dumps(report))
                (root / f"{service}.spdx.json").write_text(json.dumps(self.sbom(names)))
            with patch("scripts.check_image_audit.POLICY", policy_path):
                with redirect_stdout(io.StringIO()) as output:
                    main([directory, "--private-ci"], today=date(2026, 12, 1))
                self.assertIn("Strict release status: BLOCKED", output.getvalue())
                with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as failure:
                    main([directory], today=date(2026, 12, 1))
                self.assertEqual(failure.exception.code, 1)
