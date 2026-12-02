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
    PSYCOPG_LICENSE_PATH,
    PSYCOPG_LICENSE_SHA256,
    annotate_evidence_backed_license_blocks,
    classify,
    classify_licenses,
    compare_source_license_evidence,
    debian_source_license_proposal,
    inspect_notice_archives,
    main,
    official_platform_inventory,
    platform_proposal,
    read_doc_directory_aliases,
    read_dpkg_source_inventory,
    reconcile_source_notice_evidence,
    resolve_doc_directory,
    reviewed_keys,
    spdx_expression_allowed,
    spdx_expression_status,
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

    def test_debian_license_evidence_keeps_unverified_source_versions_provisional(self):
        def image(service, binary_name, binary_version, source_version):
            full_version = f"1:{binary_version}-1"
            purl = (
                f"pkg:deb/debian/{binary_name}@{binary_version}-1?arch=amd64"
                "&distro=debian-13&epoch=1"
            )
            package = {
                "name": binary_name,
                "versionInfo": full_version,
                "licenseDeclared": "MIT AND GPL-2.0-only",
                "externalRefs": [{"referenceType": "purl", "referenceLocator": purl}],
            }
            report = {
                "Results": [
                    {
                        "Class": "os-pkgs",
                        "Type": "debian",
                        "Packages": [
                            {
                                "Name": binary_name,
                                "Version": binary_version,
                                "Release": "1",
                                "Epoch": 1,
                                "Arch": "amd64",
                                "SrcName": "shared-source",
                                "SrcVersion": source_version,
                                "Identifier": {"PURL": purl},
                                "Licenses": ["MIT", "GPL-2.0-only"],
                                "InstalledFiles": (
                                    [f"/usr/share/doc/{binary_name}/copyright"]
                                    if binary_name == "binary-one"
                                    else []
                                ),
                            }
                        ],
                    }
                ]
            }
            return service, (report, {"packages": [package]})

        proposal = debian_source_license_proposal(
            dict(
                [
                    image("app", "binary-one", "2.0", "2.0"),
                    image("db", "binary-two", "2.0", "2.0"),
                ]
            )
        )
        self.assertEqual(proposal["source_group_count"], 1)
        self.assertEqual(proposal["binary_package_count"], 2)
        self.assertEqual(proposal["verified_source_group_count"], 0)
        self.assertEqual(proposal["unresolved_source_group_count"], 1)
        group = proposal["groups"][0]
        self.assertEqual(group["services"], ["app", "db"])
        self.assertEqual(
            group["shared_source_copyright_paths"],
            ["/usr/share/doc/binary-one/copyright"],
        )
        self.assertEqual(group["source_version"], "2.0")
        self.assertEqual(group["scanner_source_versions"], ["2.0"])
        self.assertEqual(
            group["source_version_status"],
            "UNVERIFIED_SCANNER_FIELD_MAY_OMIT_DEBIAN_REVISION",
        )
        self.assertEqual(group["binaries"][0]["version"], "1:2.0-1")
        self.assertEqual(
            group["review_status"], "PENDING_EXACT_SOURCE_VERSION_AND_OBLIGATIONS_REVIEW"
        )
        self.assertIn(
            "/api/src/shared-source/",
            group["primary_evidence_candidate"]["source_package_versions"],
        )

    def test_dpkg_source_fields_resolve_exact_revision_and_epoch(self):
        def image(service, binary_name):
            binary_version = "2.0"
            purl = f"pkg:deb/debian/{binary_name}@2.0-1?arch=amd64&distro=debian-13&epoch=1"
            return service, (
                {
                    "Results": [
                        {
                            "Class": "os-pkgs",
                            "Type": "debian",
                            "Packages": [
                                {
                                    "Name": binary_name,
                                    "Version": binary_version,
                                    "Release": "1",
                                    "Epoch": 1,
                                    "Arch": "amd64",
                                    "SrcName": "shared-source",
                                    "SrcVersion": "2.0",
                                    "Identifier": {"PURL": purl},
                                    "Licenses": ["MIT"],
                                }
                            ],
                        }
                    ]
                },
                {
                    "packages": [
                        {
                            "name": binary_name,
                            "versionInfo": "1:2.0-1",
                            "externalRefs": [{"referenceType": "purl", "referenceLocator": purl}],
                            "licenseDeclared": "MIT",
                        }
                    ]
                },
            )

        metadata = {
            service: {(name, "1:2.0-1", "amd64"): ("shared-source", "1:2.0-1")}
            for service, name in (("app", "binary-one"), ("db", "binary-two"))
        }
        proposal = debian_source_license_proposal(
            dict([image("app", "binary-one"), image("db", "binary-two")]), metadata
        )
        self.assertEqual(proposal["source_group_count"], 1)
        self.assertEqual(proposal["verified_source_group_count"], 1)
        self.assertEqual(proposal["unresolved_source_group_count"], 0)
        group = proposal["groups"][0]
        self.assertEqual(group["source_version"], "1:2.0-1")
        self.assertEqual(group["source_version_status"], "VERIFIED_FROM_IMAGE_DPKG_SOURCE_FIELDS")
        self.assertEqual(group["review_status"], "PENDING_PRIMARY_EVIDENCE_AND_OBLIGATIONS_REVIEW")
        self.assertIn(
            "/shared-source/1%3A2.0-1/",
            group["primary_evidence_candidate"]["copyright_file"],
        )

        metadata["app"][("binary-one", "1:2.0-1", "amd64")] = (
            "postgresql-19",
            "19.0-2.pgdg13+1",
        )
        pgdg = debian_source_license_proposal(dict([image("app", "binary-one")]), metadata)[
            "groups"
        ][0]
        self.assertEqual(
            pgdg["primary_evidence_candidate"]["provider"],
            "PostgreSQL Global Development Group (PGDG)",
        )
        self.assertIn(
            "postgresql-19_19.0-2.pgdg13%2B1.dsc",
            pgdg["primary_evidence_candidate"]["source_descriptor"],
        )

    def test_shared_binary_preserves_license_observation_per_image(self):
        def image(service, expression):
            binary = "shared-bin"
            purl = f"pkg:deb/debian/{binary}@1.0-1?arch=amd64"
            report = {
                "Results": [
                    {
                        "Class": "os-pkgs",
                        "Type": "debian",
                        "Packages": [
                            {
                                "Name": binary,
                                "Version": "1.0-1",
                                "SrcName": "shared-source",
                                "SrcVersion": "1.0-1",
                                "Identifier": {"PURL": purl},
                                "Licenses": [expression],
                            }
                        ],
                    }
                ]
            }
            sbom = {
                "packages": [
                    {
                        "name": binary,
                        "versionInfo": "1.0-1",
                        "externalRefs": [{"referenceType": "purl", "referenceLocator": purl}],
                        "licenseDeclared": expression,
                    }
                ]
            }
            return service, (report, sbom)

        metadata = {
            service: {("shared-bin", "1.0-1", "amd64"): ("shared-source", "1.0-1")}
            for service in ("app", "db")
        }
        proposal = debian_source_license_proposal(
            dict([image("app", "MIT"), image("db", "GPL-2.0-only")]), metadata
        )
        binary = proposal["groups"][0]["binaries"][0]
        self.assertEqual(
            binary["spdx_license_declared_by_service"],
            {"app": "MIT", "db": "GPL-2.0-only"},
        )

    def test_dpkg_source_inventory_parser_preserves_full_versions(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "app-dpkg-sources.tsv"
            path.write_text(
                "binary_package\tbinary_version\tarchitecture\tsource_package\tsource_version\n"
                "libacl1\t2.3.2-2+b1\tamd64\tacl\t2.3.2-2\n",
                encoding="utf-8",
            )
            self.assertEqual(
                read_dpkg_source_inventory(path),
                {("libacl1", "2.3.2-2+b1", "amd64"): ("acl", "2.3.2-2")},
            )
            path.write_text(
                "binary_package\tbinary_version\tarchitecture\tsource_package\tsource_version\textra\n"
                "libacl1\t2.3.2-2+b1\tamd64\tacl\t2.3.2-2\textra\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "invalid dpkg source inventory header"):
                read_dpkg_source_inventory(path)
            path.write_text(
                "binary_package\tbinary_version\tarchitecture\tsource_package\tsource_version\n"
                "libacl1\t2.3.2-2+b1\tamd64\tacl\t2.3.2-2\textra\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "malformed dpkg source inventory row"):
                read_dpkg_source_inventory(path)

    def test_source_evidence_delta_is_exact_and_unreviewed(self):
        proposal = {
            "groups": [
                {
                    "source_name": "acl",
                    "source_version": "2.3.2-2",
                    "source_version_status": "VERIFIED_FROM_IMAGE_DPKG_SOURCE_FIELDS",
                    "binaries": [
                        {
                            "name": "libacl1",
                            "version": "2.3.2-2+b1",
                            "purl": "pkg:deb/debian/libacl1@2.3.2-2+b1",
                            "spdx_license_declared_by_service": {"app": "GPL-2.0-only"},
                        }
                    ],
                }
            ]
        }
        ledger = {
            "groups": [
                {
                    "source_package": "acl",
                    "source_version": "2.3.2-2",
                    "binary_packages": [
                        {
                            "name": "libacl1",
                            "version": "2.3.2-2+b1",
                            "purl": "pkg:deb/debian/libacl1@2.3.2-2+b1",
                            "images": ["app"],
                            "scanner_spdx_expression": "GPL-2.0-only",
                        }
                    ],
                },
                {"source_package": "removed", "source_version": "1", "binary_packages": []},
            ]
        }
        delta = compare_source_license_evidence(proposal, ledger)
        self.assertEqual(len(delta["matched_source_groups"]), 1)
        self.assertEqual(
            delta["removed_source_groups"], [{"source_package": "removed", "source_version": "1"}]
        )
        self.assertEqual(delta["status"], "UNREVIEWED_INCREMENTAL_COMPARISON")

    def test_source_delta_does_not_remove_group_when_binary_source_is_unverified(self):
        proposal = {
            "groups": [
                {
                    "source_name": "acl",
                    "source_version": "2.3.2",
                    "source_version_status": "UNVERIFIED_SCANNER_FIELD_MAY_OMIT_DEBIAN_REVISION",
                    "binaries": [
                        {
                            "name": "libacl1",
                            "version": "2.3.2-2+b1",
                            "purl": "pkg:deb/debian/libacl1@2.3.2-2+b1",
                        }
                    ],
                }
            ]
        }
        ledger = {
            "groups": [
                {
                    "source_package": "acl",
                    "source_version": "2.3.2-2",
                    "binary_packages": [
                        {
                            "name": "libacl1",
                            "version": "2.3.2-2+b1",
                            "purl": "pkg:deb/debian/libacl1@2.3.2-2+b1",
                            "images": ["app"],
                            "scanner_spdx_expression": "GPL-2.0-only",
                        }
                    ],
                }
            ]
        }
        delta = compare_source_license_evidence(proposal, ledger)
        self.assertEqual(delta["removed_source_groups"], [])
        self.assertEqual(
            delta["unresolved_prior_source_groups"],
            [{"source_package": "acl", "source_version": "2.3.2-2"}],
        )

    def test_debian_source_evidence_requires_source_metadata(self):
        report = {
            "Results": [{"Class": "os-pkgs", "Type": "debian", "Packages": [{"Name": "missing"}]}]
        }
        with self.assertRaisesRegex(ValueError, "missing source metadata"):
            debian_source_license_proposal({"app": (report, {"packages": []})})

    def test_spdx_and_or_precedence_is_fail_closed(self):
        allowed = {"MIT", "BSD-3-Clause", "MIT WITH Classpath-exception-2.0"}
        cases = (
            ("MIT OR GPL-3.0-only", True),
            ("MIT AND GPL-3.0-only", False),
            ("MIT AND (BSD-3-Clause OR GPL-3.0-only)", True),
            ("(MIT OR GPL-3.0-only) AND BSD-3-Clause", True),
            ("GPL-3.0-only WITH Classpath-exception-2.0", False),
            ("MIT WITH Classpath-exception-2.0", True),
            ("MIT OR (GPL-3.0-only", False),
            ("MIT XOR GPL-3.0-only", False),
            ("LicenseRef-unknown", False),
            ("MIT OR LicenseRef-unknown", False),
            ("MIT OR GPL-3.0-only", True),
            ("MIT OR NotARealLicense-1.0", False),
            ("mit", True),
            ("MIT WITH classpath-exception-2.0", True),
            ("GPL-2.0+", False),
            ("NONE", False),
            ("NOASSERTION", False),
            ("MIT OR NOASSERTION", False),
            ("mit or GPL-3.0-only", False),
        )
        for expression, expected in cases:
            with self.subTest(expression=expression):
                self.assertEqual(spdx_expression_allowed(expression, allowed), expected)

    def test_spdx_status_distinguishes_valid_unadmitted_unknown_and_syntax(self):
        allowed = {"MIT", "MIT WITH Classpath-exception-2.0"}
        self.assertEqual(spdx_expression_status("GPL-3.0-only", allowed), "NOT_ADMITTED")
        self.assertEqual(
            spdx_expression_status("LicenseRef-unknown", allowed), "UNKNOWN_IDENTIFIER"
        )
        self.assertEqual(
            spdx_expression_status("MIT OR LicenseRef-unknown", allowed),
            "UNKNOWN_IDENTIFIER",
        )
        self.assertEqual(
            spdx_expression_status("MIT OR licenseref-unknown", allowed),
            "UNKNOWN_IDENTIFIER",
        )
        self.assertEqual(
            spdx_expression_status("MIT OR licenseRef-local", allowed, {"LicenseRef-local"}),
            "ALLOWED",
        )
        self.assertEqual(
            spdx_expression_status("MIT OR LicenseRef-local", allowed, {"LicenseRef-local"}),
            "ALLOWED",
        )
        self.assertEqual(
            spdx_expression_status("MIT OR licenseref-local", allowed, {"LicenseRef-local"}),
            "ALLOWED",
        )
        self.assertEqual(spdx_expression_status("MIT XOR GPL-3.0-only", allowed), "INVALID_SYNTAX")
        self.assertEqual(spdx_expression_status("MIT OR (GPL-3.0-only", allowed), "INVALID_SYNTAX")
        self.assertEqual(
            spdx_expression_status("MIT OR NotARealLicense-1.0", allowed),
            "UNKNOWN_IDENTIFIER",
        )
        self.assertEqual(spdx_expression_status("MIT OR NONE", allowed), "INVALID_SYNTAX")
        self.assertEqual(spdx_expression_status("MIT OR NOASSERTION", allowed), "INVALID_SYNTAX")
        self.assertEqual(spdx_expression_status("GPL-2.0+", allowed), "NOT_ADMITTED")
        self.assertEqual(
            spdx_expression_status("mit WITH classpath-exception-2.0", allowed), "ALLOWED"
        )

    def test_notice_archive_checks_runtime_licenses_and_safe_paths(self):
        with TemporaryDirectory() as directory:
            reports = Path(directory)
            files = {
                "app": [
                    "usr/share/doc/shift-manager/psycopg-3.3.9-LICENSE.txt",
                    "usr/share/doc/libpq5/copyright",
                    "usr/share/common-licenses/LGPL-3",
                ],
                "db": [
                    "usr/local/share/doc/shift-gosu/gosu/LICENSE",
                    "usr/local/share/doc/shift-gosu/go/LICENSE",
                    "usr/local/share/doc/shift-gosu/moby-user/LICENSE",
                    "usr/local/share/doc/shift-gosu/x-sys/LICENSE",
                ],
            }
            for service, paths in files.items():
                (reports / f"{service}-doc-directory-aliases.tsv").write_text("", encoding="utf-8")
                with tarfile.open(reports / f"{service}-copyrights.tar", "w") as archive:
                    for name in paths:
                        payload = (
                            (
                                Path(__file__).parents[1]
                                / "docs/third-party-notices/psycopg-3.3.9-LICENSE.txt"
                            ).read_bytes()
                            if name == PSYCOPG_LICENSE_PATH
                            else b"synthetic license text\n"
                        )
                        info = tarfile.TarInfo(name)
                        info.size = len(payload)
                        archive.addfile(info, io.BytesIO(payload))
            result = inspect_notice_archives(reports, required=True)
            self.assertEqual(result["status"], "COMPLETE")
            self.assertTrue(all(result["required_notice_checks"].values()))
            self.assertEqual(
                result["images"]["app"]["files"][PSYCOPG_LICENSE_PATH],
                PSYCOPG_LICENSE_SHA256,
            )

            with tarfile.open(reports / "db-copyrights.tar", "w") as archive:
                for name in files["db"]:
                    payload = b"" if name.endswith("/go/LICENSE") else b"nonempty\n"
                    info = tarfile.TarInfo(name)
                    info.size = len(payload)
                    archive.addfile(info, io.BytesIO(payload))
            result = inspect_notice_archives(reports)
            self.assertFalse(result["required_notice_checks"]["gosu_component_licenses"])

            with tarfile.open(reports / "app-copyrights.tar", "w") as archive:
                payload = b"bad path"
                info = tarfile.TarInfo("../escape")
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            with self.assertRaisesRegex(ValueError, "unsafe"):
                inspect_notice_archives(reports)

    def test_source_notice_reconciliation_requires_exact_hash_or_flags_review(self):
        ledger = {
            "groups": [
                {
                    "source_package": "sample",
                    "source_version": "1-1",
                    "provider": "Debian",
                    "images": ["app"],
                    "binary_packages": [
                        {
                            "name": "sample-bin",
                            "version": "1-1",
                            "purl": "pkg:deb/debian/sample-bin@1-1?arch=amd64",
                            "images": ["app"],
                        }
                    ],
                    "license_file_evidence": {
                        "path": "debian/copyright",
                        "sha256": "exact-hash",
                    },
                },
                {
                    "source_package": "generated",
                    "source_version": "2-1",
                    "provider": "Debian",
                    "images": ["app"],
                    "binary_packages": [
                        {
                            "name": "generated-bin",
                            "version": "2-1",
                            "purl": "pkg:deb/debian/generated-bin@2-1?arch=amd64",
                            "images": ["app"],
                        }
                    ],
                    "license_file_evidence": [
                        {"path": "debian/copyright.in", "sha256": "template-hash"},
                        {"path": "COPYING.LIB", "sha256": "license-hash"},
                    ],
                },
            ]
        }
        manifest = {
            "status": "COMPLETE",
            "images": {
                "app": {
                    "files": {
                        "usr/share/doc/sample-bin/copyright": "exact-hash",
                        "usr/share/doc/generated-bin/copyright": "different-hash",
                    }
                }
            },
        }
        metadata = {
            "app": {
                ("sample-bin", "1-1", "amd64"): ("sample", "1-1"),
                ("generated-bin", "2-1", "amd64"): ("generated", "2-1"),
            }
        }
        result = reconcile_source_notice_evidence(manifest, ledger, metadata)
        self.assertEqual(
            result["summary"],
            {
                "MATCHED_EXACT_SOURCE_COPYRIGHT": 1,
                "TEMPLATE_AND_INSTALLED_COPYRIGHT_PRESENT_REVIEW_GENERATION": 1,
            },
        )
        self.assertEqual(
            result["groups"][0]["images"]["app"]["exact_source_matches"], ["sample-bin"]
        )

    def test_generated_notice_composition_requires_exact_retained_inputs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source_paths = [
                "third_party/notices/debian/generated/1-1/debian/copyright.in",
                "third_party/notices/debian/generated/1-1/LICENSING",
            ]
            inputs = [b"template\n", b"license terms\n"]
            for path, payload in zip(source_paths, inputs, strict=True):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            output = b"".join(inputs)
            digest = hashlib.sha256(output).hexdigest()
            ledger = {
                "groups": [
                    {
                        "source_package": "generated",
                        "source_version": "1-1",
                        "provider": "Debian",
                        "images": ["app"],
                        "binary_packages": [
                            {
                                "name": "generated-bin",
                                "version": "1-1",
                                "purl": "pkg:deb/debian/generated-bin@1-1?arch=amd64",
                                "images": ["app"],
                            }
                        ],
                        "license_file_evidence": [
                            {
                                "path": logical,
                                "sha256": hashlib.sha256(payload).hexdigest(),
                                "retained_path": retained,
                            }
                            for logical, retained, payload in zip(
                                ["debian/copyright.in", "LICENSING"],
                                source_paths,
                                inputs,
                                strict=True,
                            )
                        ],
                        "generated_notice_compositions": [
                            {
                                "installed_path": "usr/share/doc/generated-bin/copyright",
                                "input_paths": ["debian/copyright.in", "LICENSING"],
                                "sha256": digest,
                            }
                        ],
                    }
                ]
            }
            manifest = {
                "status": "COMPLETE",
                "images": {"app": {"files": {"usr/share/doc/generated-bin/copyright": digest}}},
            }
            metadata = {"app": {("generated-bin", "1-1", "amd64"): ("generated", "1-1")}}
            with patch("scripts.check_image_audit.REPO_ROOT", root):
                result = reconcile_source_notice_evidence(manifest, ledger, metadata)
                self.assertEqual(
                    result["groups"][0]["status"], "MATCHED_GENERATED_SOURCE_COMPOSITION"
                )
                (root / source_paths[1]).unlink()
                result = reconcile_source_notice_evidence(manifest, ledger, metadata)
                self.assertEqual(
                    result["groups"][0]["status"],
                    "GENERATED_NOTICE_HASH_MATCH_SOURCE_INPUTS_NOT_RETAINED",
                )
                target = root / source_paths[1]
                target.write_bytes(b"changed terms\n")
                result = reconcile_source_notice_evidence(manifest, ledger, metadata)
                self.assertEqual(result["groups"][0]["status"], "REVIEW_REQUIRED")
                ledger["groups"][0]["license_file_evidence"][0]["retained_path"] = (
                    "../../etc/passwd"
                )
                result = reconcile_source_notice_evidence(manifest, ledger, metadata)
                self.assertEqual(result["groups"][0]["status"], "REVIEW_REQUIRED")
                self.assertEqual(
                    result["groups"][0]["images"]["app"]["binary_results"][0]["status"],
                    "GENERATED_SOURCE_INPUT_PATH_UNSAFE",
                )

    def test_notice_hash_match_requires_current_exact_binary_source_identity(self):
        ledger = {
            "groups": [
                {
                    "source_package": "expected-source",
                    "source_version": "1-1",
                    "provider": "Debian",
                    "images": ["app"],
                    "binary_packages": [
                        {
                            "name": "alias-bin",
                            "version": "1-1",
                            "purl": "pkg:deb/debian/alias-bin@1-1?arch=amd64",
                            "images": ["app"],
                        }
                    ],
                    "license_file_evidence": {
                        "path": "debian/copyright",
                        "sha256": "exact-hash",
                    },
                }
            ]
        }
        manifest = {
            "status": "COMPLETE",
            "images": {
                "app": {
                    "files": {"usr/share/doc/real-bin/copyright": "exact-hash"},
                    "doc_directory_aliases": {
                        "/usr/share/doc/alias-bin": "/usr/share/doc/real-bin"
                    },
                }
            },
        }
        metadata = {"app": {("alias-bin", "1-1", "amd64"): ("different-source", "1-1")}}
        result = reconcile_source_notice_evidence(manifest, ledger, metadata)
        image_result = result["groups"][0]["images"]["app"]
        self.assertEqual(image_result["exact_source_matches"], [])
        self.assertEqual(image_result["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            image_result["binary_results"][0]["status"],
            "CURRENT_DPKG_SOURCE_IDENTITY_MISMATCH",
        )

    def test_document_directory_alias_must_resolve_inside_doc_tree(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "aliases.tsv"
            path.write_text("/usr/share/doc/alias-bin\treal-bin\n", encoding="utf-8")
            aliases = read_doc_directory_aliases(path)
            self.assertEqual(
                resolve_doc_directory("/usr/share/doc/alias-bin/copyright", aliases),
                "/usr/share/doc/real-bin/copyright",
            )
            path.write_text("/usr/share/doc/alias-bin\t../../../etc\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "escapes /usr/share/doc"):
                read_doc_directory_aliases(path)

    def test_evidence_backed_license_blocks_remain_blocked_for_distribution(self):
        ledger = {
            "groups": [
                {
                    "source_package": "sample",
                    "source_version": "1-1",
                    "binary_packages": [
                        {
                            "name": "sample-bin",
                            "version": "1-1",
                            "purl": "pkg:deb/debian/sample-bin@1-1?arch=amd64",
                            "images": ["app"],
                        }
                    ],
                }
            ]
        }
        reconciliation = {
            "groups": [
                {
                    "source_package": "sample",
                    "source_version": "1-1",
                    "images": {
                        "app": {
                            "binary_results": [
                                {
                                    "binary_package": "sample-bin",
                                    "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                                }
                            ],
                            "exact_source_matches": ["sample-bin"],
                            "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                        }
                    },
                }
            ]
        }
        blocked = [
            ("app", "sample-bin", "1-1", "missing package identity or detected license coverage"),
            ("app", "sample-bin", "1-1", "valid SPDX expression not admitted by policy"),
        ]
        result = annotate_evidence_backed_license_blocks(blocked, ledger, reconciliation, {}, {})
        self.assertEqual(len(result), 2)
        self.assertIn("distribution obligations pending", result[0][3])
        self.assertIn("valid SPDX expression not admitted", result[1][3])
        self.assertIn("exact source copyright and installed notice matched", result[1][3])

    def test_unknown_scanner_classification_uses_exact_debian_evidence_without_approval(self):
        ledger = {
            "groups": [
                {
                    "source_package": "sample",
                    "source_version": "1-1",
                    "provider": "Debian",
                    "dep5_license_field_values": ["GPL-2+", "MIT"],
                    "binary_packages": [
                        {"name": "sample-bin", "version": "1-1", "images": ["app"]}
                    ],
                }
            ]
        }
        reconciliation = {
            "groups": [
                {
                    "source_package": "sample",
                    "source_version": "1-1",
                    "images": {
                        "app": {
                            "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                            "binary_results": [
                                {
                                    "binary_package": "sample-bin",
                                    "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                                }
                            ],
                        }
                    },
                }
            ]
        }
        result = annotate_evidence_backed_license_blocks(
            [("app", "sample-bin", "1-1", "unknown scanner license classification")],
            ledger,
            reconciliation,
            {},
            {},
        )
        self.assertEqual(len(result), 1)
        self.assertIn("source-level DEP-5 license terms identified", result[0][3])
        self.assertIn("binary file scope", result[0][3])
        self.assertIn("distribution obligations pending", result[0][3])

    def test_traditional_source_copyright_terms_resolve_scanner_gap_but_keep_block(self):
        ledger = {
            "groups": [
                {
                    "source_package": "libtasn1-6",
                    "source_version": "4.20.0-2+deb13u1",
                    "provider": "Debian",
                    "dep5_license_field_values": [],
                    "non_dep5_source_terms": {
                        "classification_status": "SOURCE_TERMS_IDENTIFIED; BINARY_FILE_SCOPE_AND_DISTRIBUTION_OBLIGATIONS_PENDING",
                        "source_license_summary": "The library is LGPL-2.1-or-later; tools are separately licensed.",
                    },
                    "binary_packages": [
                        {
                            "name": "libtasn1-6",
                            "version": "4.20.0-2+deb13u1",
                            "purl": "pkg:deb/debian/libtasn1-6@4.20.0-2+deb13u1?arch=amd64",
                            "images": ["db"],
                        }
                    ],
                }
            ]
        }
        reconciliation = {
            "groups": [
                {
                    "source_package": "libtasn1-6",
                    "source_version": "4.20.0-2+deb13u1",
                    "images": {
                        "db": {
                            "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                            "binary_results": [
                                {
                                    "binary_package": "libtasn1-6",
                                    "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                                }
                            ],
                        }
                    },
                }
            ]
        }
        result = annotate_evidence_backed_license_blocks(
            [("db", "libtasn1-6", "4.20.0-2+deb13u1", "unknown scanner license classification")],
            ledger,
            reconciliation,
            {},
            {},
        )
        self.assertEqual(len(result), 1)
        self.assertIn("non-DEP-5 source copyright terms identified", result[0][3])
        self.assertIn("binary file scope and distribution obligations pending", result[0][3])

    def test_empty_license_extraction_is_not_mislabeled_as_resolved(self):
        ledger = {
            "groups": [
                {
                    "source_package": "unclassified",
                    "source_version": "1-1",
                    "provider": "Debian",
                    "dep5_license_field_values": [],
                    "binary_packages": [
                        {"name": "unclassified-bin", "version": "1-1", "images": ["app"]}
                    ],
                }
            ]
        }
        reconciliation = {
            "groups": [
                {
                    "source_package": "unclassified",
                    "source_version": "1-1",
                    "images": {
                        "app": {
                            "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                            "binary_results": [
                                {
                                    "binary_package": "unclassified-bin",
                                    "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                                }
                            ],
                        }
                    },
                }
            ]
        }
        result = annotate_evidence_backed_license_blocks(
            [("app", "unclassified-bin", "1-1", "unknown scanner license classification")],
            ledger,
            reconciliation,
            {},
            {},
        )
        self.assertIn("license-term extraction is incomplete", result[0][3])
        self.assertNotIn("license terms identified", result[0][3])

    def test_traditional_prose_license_reviews_remain_scoped_and_unapproved(self):
        path = Path(__file__).resolve().parents[1] / "docs/source-license-evidence.json"
        ledger = json.loads(path.read_text(encoding="utf-8"))
        groups = [group for group in ledger["groups"] if group.get("non_dep5_source_terms")]
        self.assertEqual(
            {group["source_package"] for group in groups},
            {
                "debian-archive-keyring",
                "gcc-14",
                "krb5",
                "libgcrypt20",
                "libtasn1-6",
                "libxcrypt",
                "libxslt",
                "numactl",
            },
        )
        self.assertEqual(
            len(groups),
            len({(group["source_package"], group["source_version"]) for group in groups}),
        )
        for group in groups:
            with self.subTest(
                source_package=group["source_package"], source_version=group["source_version"]
            ):
                review = group["non_dep5_source_terms"]
                self.assertEqual(group["dep5_license_field_values"], [])
                self.assertIn("SOURCE_TERMS_IDENTIFIED", review["classification_status"])
                self.assertTrue(review["decision_pending"])
                self.assertIn("No mandatory paid", review["paid_license_assessment"])
                self.assertIn("FILE_LEVEL_MAPPING", group["review_status"])

    def test_pgdg_source_evidence_keeps_per_file_and_signature_review_pending(self):
        ledger = {
            "groups": [
                {
                    "source_package": "postgresql-19",
                    "source_version": "19.0-2.pgdg13+1",
                    "provider": "PGDG",
                    "binary_packages": [
                        {
                            "name": "postgresql-19",
                            "version": "19.0-2.pgdg13+1",
                            "purl": "pkg:deb/pgdg/postgresql-19@19.0-2.pgdg13+1?arch=amd64",
                            "images": ["db"],
                        }
                    ],
                }
            ]
        }
        reconciliation = {
            "groups": [
                {
                    "source_package": "postgresql-19",
                    "source_version": "19.0-2.pgdg13+1",
                    "images": {
                        "db": {
                            "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                            "binary_results": [
                                {
                                    "binary_package": "postgresql-19",
                                    "status": "MATCHED_EXACT_SOURCE_COPYRIGHT",
                                }
                            ],
                        }
                    },
                }
            ]
        }
        result = annotate_evidence_backed_license_blocks(
            [("db", "postgresql-19", "19.0-2.pgdg13+1", "unknown scanner license classification")],
            ledger,
            reconciliation,
            {},
            {},
        )
        self.assertEqual(len(result), 1)
        self.assertIn("PGDG source license terms", result[0][3])
        self.assertIn("signature", result[0][3])
        self.assertIn("commercial-use review pending", result[0][3])

    def test_psycopg_requires_exact_lgpl_and_libpq_notices_before_annotation(self):
        policy = {"packages": [{"name": "psycopg", "version": "3.3.9", "license": "LGPL-3.0-only"}]}
        blocked = [("app", "psycopg", "3.3.9", "valid SPDX expression not admitted by policy")]
        missing_notices = {"required_notice_checks": {"psycopg_license": True}}
        result = annotate_evidence_backed_license_blocks(
            blocked, {"groups": []}, {}, {}, missing_notices, policy
        )
        self.assertIn("valid SPDX expression not admitted", result[0][3])
        complete_notices = {
            "required_notice_checks": {
                "psycopg_license": True,
                "lgpl_3_text": True,
                "libpq_copyright": True,
            }
        }
        result = annotate_evidence_backed_license_blocks(
            blocked, {"groups": []}, {}, {}, complete_notices, policy
        )
        self.assertIn("LGPL-3.0-only verified", result[0][3])
        self.assertIn("conveyance and relinking obligations pending", result[0][3])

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
