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

from scripts.check_image_audit import (
    classify,
    classify_licenses,
    main,
    official_platform_inventory,
    platform_proposal,
    reviewed_keys,
    validate_sbom,
)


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
                {
                    "name": name,
                    "SPDXID": f"SPDXRef-{i}",
                    "downloadLocation": "NONE",
                    "versionInfo": "1",
                    "externalRefs": [
                        {"referenceType": "purl", "referenceLocator": f"pkg:pypi/{name}@1"}
                    ],
                    "licenseDeclared": "MIT",
                    "licenseConcluded": "MIT",
                }
                for i, name in enumerate(names)
            ],
        }

    @staticmethod
    def add_python_inventory(report, sbom):
        report["Results"].append(
            {
                "Class": "lang-pkgs",
                "Type": "python-pkg",
                "Target": "Python",
                "Packages": [
                    {
                        "Name": package["name"],
                        "Version": package["versionInfo"],
                        "Identifier": {"PURL": package["externalRefs"][0]["referenceLocator"]},
                    }
                    for package in sbom["packages"]
                ],
            }
        )
        for result in report["Results"]:
            if result["Class"] == "license":
                result["Target"] = "Python"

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
                (
                    "app",
                    app_report,
                    ["django", "asgiref", "gunicorn", "psycopg", "sqlparse", "libpq5"],
                ),
                ("db", self.report, ["fixture"]),
            ):
                report["Results"].append(
                    {
                        "Class": "license",
                        "Licenses": [
                            {"PkgName": name, "Name": "MIT", "Category": "notice"} for name in names
                        ],
                    }
                )
                sbom = self.sbom(names)
                self.add_python_inventory(report, sbom)
                (root / f"{service}-audit.json").write_text(json.dumps(report))
                (root / f"{service}.spdx.json").write_text(json.dumps(sbom))
            license_path = root / "license-policy.json"
            license_path.write_text(
                json.dumps({"allowed_expressions": ["MIT"], "private_exceptions": []})
            )
            python_path = root / "python-license-policy.json"
            python_path.write_text(
                json.dumps(
                    {
                        "packages": [
                            {"name": "django", "version": "1", "scope": "runtime", "metadata": {}}
                        ]
                    }
                )
            )
            with (
                patch("scripts.check_image_audit.POLICY", policy_path),
                patch("scripts.check_image_audit.LICENSE_POLICY", license_path),
                patch("scripts.check_image_audit.PYTHON_LICENSE_POLICY", python_path),
            ):
                with redirect_stdout(io.StringIO()) as output:
                    main([directory, "--private-ci"], today=date(2026, 12, 1))
                self.assertIn("Strict release status: BLOCKED", output.getvalue())
                proposal = json.loads((root / "platform-inventory-proposal.json").read_text())
                self.assertEqual(proposal["status"], "UNREVIEWED_CANDIDATE")
                with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as failure:
                    main([directory], today=date(2026, 12, 1))
                self.assertEqual(failure.exception.code, 1)

                app_sbom_path = root / "app.spdx.json"
                app_sbom = json.loads(app_sbom_path.read_text())
                app_sbom["packages"] = [
                    package for package in app_sbom["packages"] if package["name"] != "django"
                ]
                app_sbom_path.write_text(json.dumps(app_sbom))
                with self.assertRaisesRegex(ValueError, "Python runtime package coverage: django"):
                    main([directory, "--private-ci"], today=date(2026, 12, 1))

    def test_license_unknown_or_unapproved_blocks(self):
        sbom = self.sbom(["fixture"])
        policy = {"allowed_expressions": ["MIT"], "private_exceptions": []}
        report = {
            "Results": [
                {
                    "Class": "license",
                    "Licenses": [{"PkgName": "fixture", "Name": "MIT", "Category": "notice"}],
                }
            ]
        }
        self.add_python_inventory(report, sbom)
        _, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertFalse(blocked)
        report["Results"][0]["Licenses"][0]["Category"] = "unknown"
        _, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertEqual(len(blocked), 1)
        report["Results"][0]["Licenses"][0]["Category"] = "restricted"
        report["Results"][0]["Licenses"][0]["Name"] = "GPL-3.0-only"
        _, blocked = classify_licenses("db", report, sbom, policy)
        self.assertEqual(len(blocked), 1)
        sbom["packages"][0]["licenseDeclared"] = "NOASSERTION"
        _, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertEqual(len(blocked), 1)

    def test_license_exception_exact_and_private(self):
        sbom = self.sbom(["fixture"])
        package = sbom["packages"][0]
        package["licenseDeclared"] = package["licenseConcluded"] = "LGPL-3.0-only"
        report = {
            "Results": [
                {
                    "Class": "license",
                    "Licenses": [
                        {"PkgName": "fixture", "Name": "LGPL-3.0-only", "Category": "restricted"}
                    ],
                }
            ]
        }
        policy = {
            "allowed_expressions": ["MIT"],
            "private_exceptions": [
                {
                    "service": "db",
                    "purl": "pkg:pypi/fixture@1",
                    "version": "1",
                    "license": "LGPL-3.0-only",
                    "reference": "synthetic",
                    "rationale": "synthetic",
                }
            ],
        }
        self.add_python_inventory(report, sbom)
        deferred, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertEqual(len(deferred), 1)
        self.assertFalse(blocked)
        deferred, blocked = classify_licenses("db", report, sbom, policy)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)
        package["externalRefs"][0]["referenceLocator"] = "pkg:pypi/fixture@2"
        deferred, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertFalse(deferred)
        self.assertTrue(blocked)

    def test_upstream_platform_private_inventory_only(self):
        sbom = self.sbom(["fixture"])
        package = sbom["packages"][0]
        purl = "pkg:deb/debian/fixture@1?arch=amd64&distro=debian-13.8"
        package["externalRefs"][0]["referenceLocator"] = purl
        package["licenseDeclared"] = "NOASSERTION"
        policy = {"allowed_expressions": ["MIT"], "private_exceptions": []}
        policy["reviewed_platform"] = {
            "reference": "synthetic",
            "rationale": "synthetic",
            "packages": [{"services": ["db"], "name": "fixture", "version": "1", "purl": purl}],
        }
        inventory = {
            "Name": "fixture",
            "Version": "1",
            "Identifier": {"PURL": purl},
            "Repository": {"Class": "official"},
        }
        report = {
            "Results": [
                {"Class": "os-pkgs", "Type": "debian", "Packages": [inventory]},
                {
                    "Class": "license",
                    "Target": "OS Packages",
                    "Licenses": [{"PkgName": "fixture", "Name": "unknown", "Category": "unknown"}],
                },
            ]
        }
        deferred, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertEqual(len(deferred), 1)
        self.assertFalse(blocked)
        deferred, blocked = classify_licenses("db", report, sbom, policy)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)
        # A newly added official package with no reviewed entry must not defer.
        changed = copy.deepcopy(policy)
        changed["reviewed_platform"]["packages"] = []
        deferred, blocked = classify_licenses("db", report, sbom, changed, private_ci=True)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)

        # Even a permissive OS finding cannot supply missing Python coverage.
        finding = report["Results"][1]["Licenses"][0]
        finding.update(Name="MIT", Category="notice")
        python_package = self.sbom(["fixture"])["packages"][0]
        python_package["SPDXID"] = "SPDXRef-python-fixture"
        sbom["packages"].append(python_package)
        report["Results"].append(
            {
                "Class": "lang-pkgs",
                "Type": "python-pkg",
                "Target": "Python",
                "Packages": [
                    {
                        "Name": "fixture",
                        "Version": "1",
                        "Identifier": {"PURL": "pkg:pypi/fixture@1"},
                    }
                ],
            }
        )
        deferred, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertEqual(len(deferred), 1)
        self.assertEqual(len(blocked), 1)
        self.assertIn("missing package identity or detected license coverage", blocked[0])
        sbom["packages"].pop()
        report["Results"].pop()
        finding.update(Name="unknown", Category="unknown")
        inventory["Repository"]["Class"] = "third-party"
        deferred, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)

    def test_gosu_review_requires_exact_module_inventory(self):
        sbom = self.sbom(["fixture"])
        package = sbom["packages"][0]
        purl = "pkg:golang/fixture@1"
        package["externalRefs"][0]["referenceLocator"] = purl
        package["licenseDeclared"] = package["licenseConcluded"] = "NOASSERTION"
        policy = {
            "allowed_expressions": ["MIT"],
            "private_exceptions": [],
            "reviewed_gosu": {
                "modules": [{"name": "fixture", "version": "1", "purl": purl, "license": "MIT"}]
            },
        }
        report = {
            "Results": [
                {
                    "Class": "lang-pkgs",
                    "Type": "gobinary",
                    "Target": "usr/local/bin/gosu",
                    "Packages": [{"Name": "fixture", "Version": "1", "Identifier": {"PURL": purl}}],
                },
                {
                    "Class": "license",
                    "Target": "usr/local/bin/gosu",
                    "Licenses": [{"PkgName": "fixture", "Name": "MIT", "Category": "notice"}],
                },
            ]
        }
        binary = self.sbom(["usr/local/bin/gosu"])["packages"][0]
        binary["SPDXID"] = "SPDXRef-gosu"
        binary["primaryPackagePurpose"] = "APPLICATION"
        binary["licenseDeclared"] = binary["licenseConcluded"] = "NOASSERTION"
        del binary["externalRefs"]
        deferred, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertTrue(blocked)
        sbom["packages"].append(binary)
        deferred, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertEqual(len(deferred), 2)
        self.assertFalse(blocked)
        deferred, blocked = classify_licenses("db", report, sbom, policy)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 2)

        unrelated_sbom = self.sbom(["unrelated"])
        unrelated_report = {
            "Results": [
                {
                    "Class": "license",
                    "Licenses": [{"PkgName": "unrelated", "Name": "MIT", "Category": "notice"}],
                }
            ]
        }
        self.add_python_inventory(unrelated_report, unrelated_sbom)
        deferred, blocked = classify_licenses(
            "db", unrelated_report, unrelated_sbom, policy, private_ci=True
        )
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)
        self.assertIn("missing or changed reviewed binary/module coverage", blocked[0])

        report["Results"][0]["Packages"].append(
            {"Name": "extra", "Version": "1", "Identifier": {"PURL": "pkg:golang/extra@1"}}
        )
        deferred, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
        self.assertFalse(deferred)
        self.assertTrue(blocked)

    def test_platform_proposal_is_evidence_not_approval(self):
        purl = "pkg:deb/debian/fixture@1"
        key = ("fixture", "1", purl)
        reviewed = {
            "packages": [{"services": ["app"], "name": "fixture", "version": "1", "purl": purl}]
        }
        original = copy.deepcopy(reviewed)
        report = {
            "Results": [
                {
                    "Class": "os-pkgs",
                    "Type": "debian",
                    "Packages": [
                        {
                            "Name": "fixture",
                            "Version": "1",
                            "Identifier": {"PURL": purl},
                            "Repository": {"Class": "official"},
                        }
                    ],
                }
            ]
        }
        current = official_platform_inventory(report, {key, ("fixture", "1", "pkg:pypi/fixture@1")})
        self.assertEqual(current, {key})
        proposal = platform_proposal({"app": current, "db": current}, reviewed)
        self.assertEqual(proposal["status"], "UNREVIEWED_CANDIDATE")
        self.assertEqual(proposal["packages"][0]["services"], ["app", "db"])
        self.assertEqual(proposal["added"][0]["services"], ["db"])
        self.assertFalse(proposal["removed"])
        self.assertEqual(reviewed, original)
        report["Results"][0]["Packages"][0]["Repository"]["Class"] = "third-party"
        self.assertFalse(official_platform_inventory(report, {key}))
        self.assertEqual(
            platform_proposal({"app": set()}, reviewed)["removed"], reviewed["packages"]
        )
