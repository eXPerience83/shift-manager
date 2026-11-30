"""Ensure private exceptions cannot silently become release approval."""

import copy
import unittest
from datetime import date

from scripts.check_image_audit import classify, reviewed_keys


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
