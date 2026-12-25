"""Ensure private exceptions cannot silently become release approval."""

import copy
import hashlib
import io
import json
import tarfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.check_image_audit import (
    app_license_evidence,
    classify,
    classify_licenses,
    load_python_inventory,
    main,
    official_platform_inventory,
    platform_build_digest,
    review_platform,
    reviewed_keys,
    validate_sbom,
    verify_internal_tools,
    verify_notices,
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
                json.dumps(
                    {
                        "allowed_expressions": ["MIT"],
                        "required_notices": {"app": {}, "db": {}},
                        "app_site_packages": "site-packages",
                    }
                )
            )
            for service in ("app", "db"):
                with tarfile.open(root / f"{service}-copyrights.tar", "w"):
                    pass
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
                patch("scripts.check_image_audit.app_license_evidence", return_value=None),
                patch("scripts.check_image_audit.LICENSE_POLICY", license_path),
                patch(
                    "scripts.check_image_audit.load_python_inventory",
                    return_value=json.loads(python_path.read_text()),
                ),
            ):
                with redirect_stdout(io.StringIO()) as output:
                    main([directory, "--private-ci"], today=date(2026, 12, 1))
                self.assertIn("Strict release status: BLOCKED", output.getvalue())
                with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as failure:
                    main([directory], today=date(2026, 12, 1))
                self.assertEqual(failure.exception.code, 1)

                for services in (("app",), ("db",), ("app", "db")):
                    with self.subTest(services=services):
                        original = {}
                        for service in services:
                            path = root / f"{service}.spdx.json"
                            original[path] = path.read_text()
                            sbom = json.loads(original[path])
                            package = self.sbom(["ruff"])["packages"][0]
                            package["SPDXID"] = "SPDXRef-ruff"
                            sbom["packages"].append(package)
                            path.write_text(json.dumps(sbom))
                        try:
                            inventory = json.loads(python_path.read_text())
                            inventory["packages"].append(
                                {
                                    "name": "ruff",
                                    "version": "1",
                                    "scope": "dev",
                                    "metadata": {},
                                    "notice_review": "pr-evidence",
                                }
                            )
                            with patch(
                                "scripts.check_image_audit.load_python_inventory",
                                return_value=inventory,
                            ):
                                for flags in ([], ["--private-ci"]):
                                    with (
                                        redirect_stdout(io.StringIO()) as output,
                                        self.assertRaises(SystemExit) as failure,
                                    ):
                                        main([directory, *flags], today=date(2026, 12, 1))
                                    self.assertEqual(failure.exception.code, 1)
                                    report = output.getvalue()
                                    for service in services:
                                        self.assertIn(
                                            f"LICENSE BLOCKING: {service} ruff 1 "
                                            "internal-only Python package found",
                                            report,
                                        )
                                    self.assertIn("app: vulnerability counts", report)
                                    self.assertIn("db: vulnerability counts", report)
                                    self.assertIn("Strict release status: BLOCKED", report)
                        finally:
                            for path, content in original.items():
                                path.write_text(content)

                app_sbom_path = root / "app.spdx.json"
                app_sbom = json.loads(app_sbom_path.read_text())
                app_sbom["packages"] = [
                    package for package in app_sbom["packages"] if package["name"] != "django"
                ]
                app_sbom_path.write_text(json.dumps(app_sbom))
                with self.assertRaisesRegex(ValueError, "Python runtime package coverage: django"):
                    main([directory, "--private-ci"], today=date(2026, 12, 1))

    def test_unknown_alternative_is_not_admitted(self):
        sbom = self.sbom(["fixture"])
        package = sbom["packages"][0]
        package["licenseDeclared"] = "MIT OR LicenseRef-unknown"
        report = {
            "Results": [
                {
                    "Class": "license",
                    "Licenses": [{"PkgName": "fixture", "Name": "MIT", "Category": "notice"}],
                }
            ]
        }
        self.add_python_inventory(report, sbom)
        policy = {"allowed_expressions": ["MIT"]}
        _, blocked = classify_licenses("app", report, sbom, policy)
        self.assertEqual(blocked[0][-1], "unapproved license expression")

    def test_license_unknown_or_unapproved_blocks(self):
        sbom = self.sbom(["fixture"])
        policy = {"allowed_expressions": ["MIT"]}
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
        inventory = load_python_inventory()
        driver = next(item for item in inventory["packages"] if item["name"] == "psycopg")
        required = {}
        exception = app_license_evidence(inventory, "site-packages", required)
        version = driver["version"]
        path = f"site-packages/psycopg-{version}.dist-info/licenses/LICENSE.txt"
        self.assertEqual(required, {path: driver["notice_sha256"]["LICENSE.txt"]})
        sbom = self.sbom(["psycopg"])
        package = sbom["packages"][0]
        package["versionInfo"] = version
        package["externalRefs"][0]["referenceLocator"] = f"pkg:pypi/psycopg@{version}"
        package["licenseDeclared"] = package["licenseConcluded"] = "LGPL-3.0-only"
        report = {
            "Results": [
                {
                    "Class": "license",
                    "Licenses": [
                        {"PkgName": "psycopg", "Name": "LGPL-3.0-only", "Category": "restricted"}
                    ],
                }
            ]
        }
        policy = {"allowed_expressions": ["MIT"]}
        self.add_python_inventory(report, sbom)
        for service, private in (("app", True), ("app", False), ("db", True)):
            with self.subTest(service=service, private=private):
                deferred, blocked = classify_licenses(
                    service, report, sbom, policy, private_ci=private, app_exception=exception
                )
                self.assertEqual(bool(deferred), service == "app" and private)
                self.assertEqual(bool(blocked), not deferred)
        for field, value in (
            ("versionInfo", "999.0.0"),
            ("licenseDeclared", "NOASSERTION"),
            ("externalRefs", [{"referenceType": "purl", "referenceLocator": "pkg:pypi/psycopg@2"}]),
        ):
            with self.subTest(field=field):
                changed = copy.deepcopy(sbom)
                changed["packages"][0][field] = value
                deferred, blocked = classify_licenses(
                    "app", report, changed, policy, private_ci=True, app_exception=exception
                )
                self.assertFalse(deferred)
                self.assertTrue(blocked)

        package["licenseDeclared"] = package["licenseConcluded"] = "MIT"
        report["Results"][0]["Licenses"][0]["Name"] = "MIT"
        deferred, blocked = classify_licenses(
            "app", report, sbom, policy, private_ci=True, app_exception=exception
        )
        self.assertFalse(deferred)
        self.assertTrue(blocked)

    def test_upstream_platform_private_inventory_only(self):
        sbom = self.sbom(["fixture"])
        package = sbom["packages"][0]
        purl = "pkg:deb/debian/fixture@1?arch=amd64&distro=debian-13.8"
        package["externalRefs"][0]["referenceLocator"] = purl
        package["licenseDeclared"] = "NOASSERTION"
        policy = {"allowed_expressions": ["MIT"]}
        approved = {("fixture", "1", purl)}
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
        deferred, blocked = classify_licenses(
            "db", report, sbom, policy, private_ci=True, approved_platform=approved
        )
        self.assertEqual(len(deferred), 1)
        self.assertFalse(blocked)
        deferred, blocked = classify_licenses("db", report, sbom, policy)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)
        # A newly added official package with no reviewed entry must not defer.
        deferred, blocked = classify_licenses("db", report, sbom, policy, private_ci=True)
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
        deferred, blocked = classify_licenses(
            "db", report, sbom, policy, private_ci=True, approved_platform=approved
        )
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

    def test_internal_tool_discovered_in_either_image_scan_is_rejected(self):
        policy = {
            "packages": [
                {"name": "fixture", "version": "1", "scope": "runtime", "metadata": {}},
                {"name": "ruff", "version": "1", "scope": "dev", "notice_review": "pr-evidence"},
            ]
        }
        runtime = ("fixture", "1", "pkg:pypi/fixture@1")
        internal = ("ruff", "2", "pkg:pypi/ruff@2")
        sbom = self.sbom(["fixture"])
        for in_sbom, in_inventory in ((True, False), (False, True), (True, True)):
            with self.subTest(sbom=in_sbom, inventory=in_inventory):
                candidate = copy.deepcopy(sbom)
                if in_sbom:
                    candidate["packages"].extend(self.sbom(["ruff"])["packages"])
                observed = {runtime, internal} if in_inventory else {runtime}
                for service in ("app", "db"):
                    findings = verify_internal_tools(service, candidate, observed, policy)
                    self.assertTrue(findings)
                    self.assertTrue(all(row[0] == service and row[1] == "ruff" for row in findings))
        self.assertEqual(verify_internal_tools("db", sbom, {runtime}, policy), [])

    def test_gosu_review_requires_exact_module_inventory(self):
        sbom = self.sbom(["fixture"])
        package = sbom["packages"][0]
        purl = "pkg:golang/fixture@1"
        package["externalRefs"][0]["referenceLocator"] = purl
        package["licenseDeclared"] = package["licenseConcluded"] = "NOASSERTION"
        policy = {
            "allowed_expressions": ["MIT"],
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

    def test_official_platform_label_is_required(self):
        purl = "pkg:deb/debian/fixture@1"
        key = ("fixture", "1", purl)
        package = {
            "Name": "fixture",
            "Version": "1",
            "Identifier": {"PURL": purl},
            "Repository": {"Class": "official"},
        }
        report = {"Results": [{"Class": "os-pkgs", "Type": "debian", "Packages": [package]}]}
        self.assertEqual(official_platform_inventory(report, {key}), {key})
        package["Repository"]["Class"] = "third-party"
        self.assertFalse(official_platform_inventory(report, {key}))

    def test_platform_delta_detects_source_change(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            header = "binary_package\tbinary_version\tarchitecture\tsource_package\tsource_version"
            purl = "pkg:deb/debian/demo@1"
            row = "demo\t1\tall\tdemo\t1"
            baseline = root / "baseline.tsv"
            baseline.write_text(f"{header}\tpurl\treviewed_origin\n{row}\t{purl}\tDebian main\n")
            policy = {
                "inventories": {
                    "app": {
                        "path": baseline.name,
                        "sha256": hashlib.sha256(baseline.read_bytes()).hexdigest(),
                    }
                },
                "build_inputs": {"app": {}},
            }
            observed = root / "app-dpkg-sources.tsv"
            inventory = {("demo", "1", purl)}
            with patch("scripts.check_image_audit.DOCS", root):
                observed.write_text(f"{header}\n{row}\n")
                self.assertEqual(review_platform("app", root, policy, inventory), inventory)
                self.assertFalse(review_platform("app", root, policy, set()))
                observed.write_text(f"{header}\n{row}~changed\n")
                self.assertFalse(review_platform("app", root, policy, inventory))
            delta = json.loads((root / "app-platform-delta.json").read_text())
            self.assertEqual(delta["added"][0][-1], "1~changed")

    def test_platform_delta_reports_changed_and_missing_build_inputs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            docs = root / "docs"
            docs.mkdir()
            header = "binary_package\tbinary_version\tarchitecture\tsource_package\tsource_version"
            purl = "pkg:deb/debian/demo@1"
            row = "demo\t1\tall\tdemo\t1"
            baseline = docs / "baseline.tsv"
            baseline.write_text(f"{header}\tpurl\treviewed_origin\n{row}\t{purl}\tDebian main\n")
            build_input = root / "Dockerfile"
            build_input.write_text("FROM python:3.15\n")
            expected = hashlib.sha256(build_input.read_bytes()).hexdigest()
            policy = {
                "inventories": {
                    "app": {
                        "path": baseline.name,
                        "sha256": hashlib.sha256(baseline.read_bytes()).hexdigest(),
                    }
                },
                "build_inputs": {"app": {build_input.name: expected}},
            }
            observed = root / "app-dpkg-sources.tsv"
            inventory = {("demo", "1", purl)}
            observed.write_text(f"{header}\n{row}\n")
            with patch("scripts.check_image_audit.DOCS", docs):
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(review_platform("app", root, policy, inventory), inventory)
                self.assertEqual(output.getvalue(), "")

                build_input.write_text("FROM python:3.16\n")
                with redirect_stdout(io.StringIO()) as output:
                    self.assertFalse(review_platform("app", root, policy, inventory))
                changed = json.loads((root / "app-platform-delta.json").read_text())
                observed_digest = hashlib.sha256(build_input.read_bytes()).hexdigest()
                self.assertEqual(changed["added"], [])
                self.assertEqual(changed["removed"], [])
                self.assertEqual(changed["scanner_added"], [])
                self.assertEqual(changed["scanner_removed"], [])
                self.assertFalse(changed["build_inputs_match"])
                self.assertEqual(
                    changed["build_input_mismatches"],
                    [{"path": "Dockerfile", "expected": expected, "observed": observed_digest}],
                )
                self.assertIn(
                    f"path=Dockerfile expected={expected} observed={observed_digest}",
                    output.getvalue(),
                )

                transition = {"path": "Dockerfile", "from": expected, "to": observed_digest}
                policy["build_input_transition"] = transition
                self.assertEqual(review_platform("app", root, policy, inventory), inventory)
                with redirect_stdout(io.StringIO()):
                    self.assertFalse(review_platform("app", root, policy, set()))
                    transition["from"] = "0" * 64
                    self.assertFalse(review_platform("app", root, policy, inventory))
                    transition["from"] = expected
                    build_input.write_text("FROM python:3.17\n")
                    self.assertFalse(review_platform("app", root, policy, inventory))

                build_input.unlink()
                with redirect_stdout(io.StringIO()) as output:
                    self.assertFalse(review_platform("app", root, policy, inventory))
                missing = json.loads((root / "app-platform-delta.json").read_text())
                self.assertFalse(missing["build_inputs_match"])
                self.assertEqual(
                    missing["build_input_mismatches"],
                    [{"path": "Dockerfile", "expected": expected, "observed": None}],
                )
                self.assertIn("path=Dockerfile", output.getvalue())
                self.assertIn("observed=MISSING", output.getvalue())

    def test_uv_build_reference_only_normalizes_exact_pinned_copy(self):
        reference = (
            "COPY --from=ghcr.io/astral-sh/uv:0.13.15@sha256:" + "a" * 64 + " /uv /usr/local/bin/uv"
        )
        candidate = reference.replace("0.13.15", "0.14.0").replace("a" * 64, "b" * 64)
        baseline = f"FROM base AS builder\n{reference}\nFROM base AS runtime\n".encode()
        changed = baseline.replace(reference.encode(), candidate.encode())
        expected = hashlib.sha256(baseline).hexdigest()
        self.assertEqual(platform_build_digest(changed, reference), expected)
        self.assertNotEqual(platform_build_digest(changed), expected)
        for invalid in (
            changed.replace(b"FROM base AS runtime", b"FROM other AS runtime"),
            changed.replace(b"ghcr.io/astral-sh/uv", b"ghcr.io/other/uv"),
            changed.replace(b"/usr/local/bin/uv", b"/usr/local/bin/other"),
            changed.replace(b"@sha256:" + b"b" * 64, b""),
            changed + candidate.encode() + b"\n",
        ):
            with self.subTest(invalid=invalid):
                self.assertNotEqual(platform_build_digest(invalid, reference), expected)

    def test_required_notice_is_present_and_unchanged(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "notices.tar"
            content = b"example notice"
            member = tarfile.TarInfo("notice")
            member.size = len(content)
            with tarfile.open(archive, "w") as stream:
                stream.addfile(member, io.BytesIO(content))
            verify_notices(archive, {"notice": hashlib.sha256(content).hexdigest()})
            with self.assertRaisesRegex(ValueError, "changed required notice"):
                verify_notices(archive, {"notice": "0" * 64})
            with self.assertRaisesRegex(ValueError, "missing required notices"):
                verify_notices(archive, {"missing": "0" * 64})
