"""Ensure private exceptions cannot silently become release approval."""

import copy
import hashlib
import io
import json
import tarfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import critical_admission
from scripts.check_image_audit import (
    amd64_manifest,
    app_license_evidence,
    built_identity,
    built_scope,
    changed_bases,
    classify,
    classify_licenses,
    fingerprint,
    layer_programs,
    license_changes,
    load_python_inventory,
    main,
    native_source_evidence,
    official_platform_inventory,
    platform_recipe,
    private_exposure,
    private_findings,
    review_critical,
    review_gosu,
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

    def test_private_summary_changes_with_patch_or_exploitation(self):
        self.report.update(SchemaVersion=2, ArtifactType="container_image")
        self.report["Metadata"]["ImageID"] = "sha256:" + "a" * 64
        with TemporaryDirectory() as directory:
            root = Path(directory)
            summary = root / "summary"
            with patch.dict("os.environ", GITHUB_STEP_SUMMARY=str(summary)):
                fingerprints = []
                for known, fixed in (
                    (set(), ""),
                    ({self.vuln["VulnerabilityID"]}, ""),
                    (set(), "2"),
                ):
                    self.vuln["FixedVersion"] = fixed
                    private_findings(root, "db", self.report, known)
                    evidence = json.loads((root / "db-findings.json").read_text())
                    fingerprints.append(evidence["fingerprint"])
                self.assertEqual(len(set(fingerprints)), 3)
                self.assertIn("known exploited=1", summary.read_text())
                self.assertIn("patch available=1", summary.read_text())
                self.report["Metadata"]["ImageID"] = "latest"
                with self.assertRaises(ValueError):
                    private_findings(root, "db", self.report, set())

    def test_owner_decision_for_exact_built_images(self):
        with TemporaryDirectory() as directory:
            reports = Path(directory)
            images = ["sha256:" + digit * 64 for digit in "ab"]
            for service, image in zip(("app", "db"), images, strict=True):
                (reports / f"{service}-image.txt").write_text(f"{image} linux/amd64 []")
                layers = ["sha256:" + "f" * 64]
                (reports / f"{service}-layers.txt").write_text(f"{image} {json.dumps(layers)}")
                report = {
                    "SchemaVersion": 2,
                    "ArtifactType": "container_image",
                    "ArtifactName": f"/images/{service}.tar",
                    "Metadata": {
                        "ImageID": "sha256:" + "e" * 64,
                        "DiffIDs": layers,
                        "ImageConfig": {"os": "linux", "architecture": "amd64"},
                    },
                }
                built_identity(reports, service, image, report)
                for bad in (
                    dict(report, SchemaVersion=999),
                    dict(report, ArtifactType="filesystem"),
                    dict(report, Metadata={**report["Metadata"], "ImageID": "latest"}),
                    dict(report, Metadata={**report["Metadata"], "DiffIDs": []}),
                ):
                    with self.assertRaises(ValueError):
                        built_identity(reports, service, image, bad)
                with self.assertRaises(ValueError):
                    built_identity(reports, service, "other", report)
            (reports / "source-commit.txt").write_text("c" * 40)
            (reports / "scanner.txt").write_text("trivy@sha256:" + "d" * 64)
            scope = built_scope(reports, images)
            findings = [("db", "CVE-2099-1234", "fixture", "1", "")]
            with redirect_stdout(io.StringIO()) as output:
                self.assertFalse(review_critical(scope, findings, None))
            digest = output.getvalue().split()[-1]
            now = datetime.now(UTC)
            expiry = (now + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
            comment = {
                "id": 42,
                "user": {"id": 16572400, "login": "eXPerience83", "type": "User"},
                "author_association": "OWNER",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "issue_url": "https://api.github.com/repos/eXPerience83/shift-manager/issues/171",
                "body": f"Accept CRITICAL {digest} until {expiry} because synthetic test",
            }
            with patch.object(critical_admission, "read_comments", return_value=comment) as read:
                self.assertTrue(review_critical(scope, findings, "42"))
                for changed in (
                    {"user": None},
                    {"user": {**comment["user"], "id": 0}},
                    {"updated_at": expiry},
                    {"issue_url": "other"},
                    {"body": comment["body"].replace(expiry, "2000-01-01T00:00:00Z")},
                ):
                    read.return_value = {**comment, **changed}
                    with self.assertRaises(ValueError):
                        review_critical(scope, findings, "42")
                read.return_value = comment
                with self.assertRaises(ValueError):
                    review_critical(scope, [(*findings[0][:-1], "2")], "42")
                with self.assertRaises(ValueError):
                    review_critical(built_scope(reports, images[::-1]), findings, "42")
        for args in (
            ["--private-ci", "--critical-decision", "42"],
            ["--private-ci", "--built-images", *images],
        ):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
                main([directory, *args])
            self.assertEqual(failure.exception.code, 2)

    def test_kev_outage_keeps_findings_with_unknown_exploitation(self):
        self.report.update(SchemaVersion=2, ArtifactType="container_image")
        self.report["Metadata"]["ImageID"] = "sha256:" + "a" * 64
        with TemporaryDirectory() as directory, redirect_stdout(io.StringIO()) as output:
            root = Path(directory)
            private_findings(root, "db", self.report, None)
            self.assertIn("known exploited=unavailable", output.getvalue())
            self.assertIsNone(
                json.loads((root / "db-findings.json").read_text())["findings"][0][-1]
            )

    def test_temporary_matches_are_history_even_before_expiry(self):
        _, deferred, blocked = classify("db", self.report, self.policy, self.keys)
        self.assertFalse(deferred)
        self.assertEqual(len(blocked), 1)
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

    def test_conditional_decisions_require_the_named_programs_to_be_absent(self):
        entry = self.policy["entries"][0]
        entry["requires_absent"] = ["krb5kdc", "kadmind"]
        for today in (date(2026, 12, 1), date(2026, 12, 30)):
            for programs in (set(), {"krb5kdc"}, {"kadmind"}, {"krb5kdc", "kadmind"}):
                with self.subTest(today=today, programs=programs):
                    keys = reviewed_keys(self.policy, today, absent={"db": programs})
                    _, accepted, blocked = classify("db", self.report, self.policy, keys)
                    self.assertEqual(bool(accepted), len(programs) == 2)
                    self.assertEqual(bool(blocked), len(programs) != 2)
            self.assertFalse(
                reviewed_keys(self.policy, today, absent={"app": {"krb5kdc", "kadmind"}})
            )
        for bad in (None, [], ["unknown"], "sqlite3"):
            entry["requires_absent"] = bad
            with self.assertRaises(ValueError):
                reviewed_keys(self.policy, date(2026, 12, 1))

    def test_private_probe_reads_inherited_layers_without_extracting(self):
        def add(tar, name, data):
            item = tarfile.TarInfo(name)
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))

        with TemporaryDirectory() as directory:
            path = Path(directory) / "image.tar"
            with tarfile.open(path, "w") as archive:
                add(archive, "manifest.json", b'[{"Layers":["base.tar","app.tar"]}]')
                for name, file in (
                    ("base.tar", "usr/sbin/krb5kdc"),
                    ("app.tar", "usr/bin/sqlite3"),
                ):
                    layer = io.BytesIO()
                    with tarfile.open(fileobj=layer, mode="w:gz") as tar:
                        add(tar, file, b"example")
                        add(tar, "usr/lib/other", b"unrelated")
                    add(archive, name, layer.getvalue())
            self.assertEqual(layer_programs(path), {"krb5kdc", "sqlite3"})
            self.assertEqual(list(path.parent.iterdir()), [path])
            with tarfile.open(path, "w") as archive:
                add(archive, "manifest.json", b'[{"Layers":["missing.tar"]}]')
            with self.assertRaises(KeyError):
                layer_programs(path)

    def test_absence_evidence_is_bound_to_the_image_and_exposure(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            policy = json.loads(
                (Path(__file__).parents[1] / "docs/private-ci-vulnerabilities.json").read_text()
            )
            for path in policy["exposure_inputs"]:
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"reviewed")
                policy["exposure_inputs"][path] = hashlib.sha256(b"reviewed").hexdigest()
            workflow = root / "workflow-identity.txt"
            digest = policy["exposure_inputs"][".github/workflows/containers.yml"]
            workflow.write_text(f"{'d' * 40} {digest}\n")
            self.report["Results"][0]["Packages"] = [{"Name": "libsqlite3-0"}]
            self.report["Results"][0]["Vulnerabilities"] = []
            identity = "sha256:" + "f" * 64
            layers = ["sha256:" + "a" * 64]
            self.report["ArtifactName"] = "/images/db.tar"
            self.report["Metadata"]["DiffIDs"] = layers
            self.report["Metadata"]["ImageConfig"]["os"] = "linux"
            (root / "db-image.txt").write_text(f"{identity} linux/amd64 []")
            probe = root / "db-exposure.txt"
            line = f"{identity} {json.dumps(layers)}\n"
            inventory = root / "db-dpkg-sources.tsv"
            inventory.write_text(
                "binary_package\tbinary_version\tarchitecture\tsource_package\tsource_version\n"
                "libsqlite3-0\t1\tamd64\tsqlite3\t1\n"
            )
            with patch("scripts.check_image_audit.DOCS", root / "docs"):
                for bad in (
                    line,
                    line + "unknown\nchecked\n",
                    line.replace("f", "e") + "checked\n",
                    line.replace("a" * 64, "b" * 64) + "checked\n",
                ):
                    probe.write_text(bad)
                    with self.assertRaises(ValueError):
                        private_exposure(root, policy, "db", self.report)
                probe.write_text(line + "kadmind\nchecked\n")
                self.assertEqual(
                    private_exposure(root, policy, "db", self.report), {"sqlite3", "krb5kdc"}
                )
                inventory.write_text(inventory.read_text() + "sqlite3\t1\tamd64\tsqlite3\t1\n")
                self.assertEqual(private_exposure(root, policy, "db", self.report), {"krb5kdc"})
                self.report["Results"][0]["Packages"] = []
                with self.assertRaisesRegex(ValueError, "missing Debian package coverage"):
                    private_exposure(root, policy, "db", self.report)
                self.report["Results"][0]["Packages"] = [{"Name": "libsqlite3-0"}]
                workflow.write_text(f"{'d' * 40} {'0' * 64}\n")
                with self.assertRaisesRegex(ValueError, "Executed workflow differs"):
                    private_exposure(root, policy, "db", self.report)
                workflow.write_text(f"{'d' * 40} {digest}\n")
                (root / "docker/init-app-role.sql").write_text("changed")
                with self.assertRaisesRegex(ValueError, "exposure changed"):
                    private_exposure(root, policy, "db", self.report)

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
                for day in (29, 30):
                    with redirect_stdout(io.StringIO()) as output:
                        main([directory, "--private-ci"], today=date(2026, 12, day))
                    self.assertIn("HIGH REVIEW: db", output.getvalue())
                    self.assertIn("Strict release status: PASS", output.getvalue())
                with redirect_stdout(io.StringIO()) as output:
                    main([directory], today=date(2026, 12, 30))
                self.assertIn("HIGH REVIEW: db", output.getvalue())
                self.assertIn("Strict release status: PASS", output.getvalue())
                previous = root / "previous"
                previous.mkdir()
                (previous / "db-license-delta.json").write_text("{}")
                with redirect_stdout(io.StringIO()):
                    main([directory, "--compare-reports", str(previous)], today=date(2026, 12, 30))
                for service in ("app", "db"):
                    report = json.loads((root / f"{service}-license-delta.json").read_text())
                    self.assertEqual(report["comparison"]["status"], "UNAVAILABLE")
                for service in ("app", "db"):
                    (previous / f"{service}-license-delta.json").write_text("{}")
                circular = {}
                circular["nested"] = circular
                with (
                    patch(
                        "scripts.check_image_audit.license_changes",
                        side_effect=[RecursionError, circular],
                    ),
                    redirect_stdout(io.StringIO()) as output,
                ):
                    main([directory, "--compare-reports", str(previous)], today=date(2026, 12, 30))
                self.assertIn("Strict release status: PASS", output.getvalue())
                for service, reason in (("app", "RecursionError"), ("db", "ValueError")):
                    report = json.loads((root / f"{service}-license-delta.json").read_text())
                    self.assertEqual(
                        report["comparison"], {"status": "UNAVAILABLE", "reason": reason}
                    )
                db_sbom_path = root / "db.spdx.json"
                original_sbom = db_sbom_path.read_text()
                db_sbom = json.loads(original_sbom)
                db_sbom["packages"].append(
                    dict(db_sbom["packages"][0], SPDXID="SPDXRef-unknown", versionInfo=None)
                )
                db_sbom_path.write_text(json.dumps(db_sbom))
                tools = json.loads(python_path.read_text())
                tools["packages"].append(
                    {"name": "fixture", "scope": "dev", "notice_review": "pr-evidence"}
                )
                with (
                    patch("scripts.check_image_audit.load_python_inventory", return_value=tools),
                    patch("scripts.check_image_audit.license_changes", side_effect=RecursionError),
                    redirect_stdout(io.StringIO()) as output,
                    self.assertRaises(SystemExit) as failure,
                ):
                    main([directory, "--compare-reports", str(previous)])
                self.assertEqual(failure.exception.code, 1)
                self.assertIn("Strict release status: BLOCKED", output.getvalue())
                for service in ("app", "db"):
                    report = json.loads((root / f"{service}-license-delta.json").read_text())
                    self.assertEqual(report["comparison"]["status"], "UNAVAILABLE")
                    self.assertEqual(report["comparison"]["reason"], "RecursionError")
                self.assertEqual([row["version"] for row in report["observations"]], [None, "1"])
                self.assertIn(
                    "internal-only Python package found", {x[-1] for x in report["blocking"]}
                )
                self.assertIn(
                    "missing package identity or detected license coverage",
                    {x[-1] for x in report["blocking"]},
                )
                db_sbom_path.write_text(original_sbom)
                db_report = root / "db-audit.json"
                changed = json.loads(db_report.read_text())
                changed["Results"][0]["Vulnerabilities"].append(
                    dict(self.vuln, VulnerabilityID="CVE-2099-5678", Severity="CRITICAL")
                )
                db_report.write_text(json.dumps(changed))
                with redirect_stdout(io.StringIO()) as output:
                    main([directory, "--private-ci"], today=date(2026, 12, 30))
                self.assertIn("HIGH REVIEW: db", output.getvalue())
                self.assertIn("PUBLICATION BLOCKER: db CVE-2099-5678", output.getvalue())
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

                # The CLI must verify both identities even when no decision is needed.
                images = ["sha256:" + digit * 64 for digit in "ab"]
                (root / "source-commit.txt").write_text("c" * 40)
                (root / "scanner.txt").write_text("trivy@sha256:" + "d" * 64)
                for service, image in zip(("app", "db"), images, strict=True):
                    layers = ["sha256:" + "f" * 64]
                    (root / f"{service}-image.txt").write_text(f"{image} linux/amd64 []")
                    (root / f"{service}-layers.txt").write_text(f"{image} {json.dumps(layers)}")
                    path = root / f"{service}-audit.json"
                    clean = json.loads(path.read_text())
                    clean["Results"][0]["Vulnerabilities"] = []
                    clean.update(
                        SchemaVersion=2,
                        ArtifactType="container_image",
                        ArtifactName=f"/images/{service}.tar",
                    )
                    clean["Metadata"].update(ImageID="sha256:" + "e" * 64, DiffIDs=layers)
                    clean["Metadata"]["ImageConfig"]["os"] = "linux"
                    path.write_text(json.dumps(clean))
                with redirect_stdout(io.StringIO()) as output:
                    main([directory, "--built-images", *images])
                self.assertIn("Strict release status: PASS", output.getvalue())
                for mismatched in ([images[1], images[0]], [images[0], "sha256:" + "0" * 64]):
                    with (
                        redirect_stdout(io.StringIO()),
                        self.assertRaisesRegex(ValueError, "exact built AMD64"),
                    ):
                        main([directory, "--built-images", *mismatched])

                db_report = root / "db-audit.json"
                changed = json.loads(db_report.read_text())
                changed["Results"][0]["Vulnerabilities"] = [
                    self.vuln,
                    dict(self.vuln, VulnerabilityID="CVE-2099-5678", Severity="CRITICAL"),
                ]
                db_report.write_text(json.dumps(changed))
                with (
                    patch.object(
                        critical_admission, "read_comments", side_effect=ValueError("Expired")
                    ),
                    redirect_stdout(io.StringIO()) as output,
                    self.assertRaises(SystemExit) as failure,
                ):
                    main([directory, "--built-images", *images, "--critical-decision", "42"])
                self.assertEqual(failure.exception.code, 1)
                self.assertIn("BLOCKING: db", output.getvalue())
                self.assertIn("Strict release status: BLOCKED", output.getvalue())
                with (
                    patch("scripts.check_image_audit.review_critical", return_value=True) as review,
                    redirect_stdout(io.StringIO()) as output,
                ):
                    main([directory, "--built-images", *images, "--critical-decision", "42"])
                self.assertEqual(
                    review.call_args.args[1], [("db", "CVE-2099-5678", "fixture", "1", "")]
                )
                self.assertIn("HIGH REVIEW: db", output.getvalue())
                self.assertIn("EXPLICIT CRITICAL DECISION: db", output.getvalue())
                self.assertIn("Strict release status: PASS", output.getvalue())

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

    def platform_fixture(self, root):
        docs = root / "docs"
        docs.mkdir()
        header = "binary_package\tbinary_version\tarchitecture\tsource_package\tsource_version"
        purl = "pkg:deb/debian/demo@1?arch=all"
        row = "demo\t1\tall\tdemo\t1"
        baseline = docs / "baseline.tsv"
        baseline.write_text(f"{header}\tpurl\treviewed_origin\n{row}\t{purl}\tDebian main\n")
        (root / "app-dpkg-sources.tsv").write_text(f"{header}\n{row}\n")
        (root / "pyproject.toml").write_text('[tool.uv]\nrequired-version = "==1.2.3"\n')
        recipe = self.app_recipe()
        (root / "Dockerfile").write_bytes(recipe)
        (root / "compose.yaml").write_text("services: {}\n")
        layers = ["sha256:" + letter * 64 for letter in "abc"]
        metadata = {
            "DiffIDs": layers,
            "Layers": [{"DiffID": item} for item in layers],
            "ImageConfig": {
                "os": "linux",
                "architecture": "amd64",
                "rootfs": {"diff_ids": layers.copy()},
            },
        }
        digest, refs = platform_recipe("app", recipe, "==1.2.3")
        policy = {
            "inventories": {
                "app": {
                    "path": baseline.name,
                    "sha256": hashlib.sha256(baseline.read_bytes()).hexdigest(),
                }
            },
            "build_inputs": {
                "app": {
                    "Dockerfile": digest,
                    "compose.yaml": hashlib.sha256(
                        (root / "compose.yaml").read_bytes()
                    ).hexdigest(),
                }
            },
            "bases": {
                "app": {
                    "index": refs["base"].split("@")[1],
                    "amd64": "sha256:" + "d" * 64,
                    "layers": 2,
                    "diff_ids_sha256": fingerprint(layers[:2]),
                }
            },
        }
        return policy, {("demo", "1", purl)}, metadata

    def app_recipe(self):
        return (
            f"FROM python:3.15.3-slim-trixie@sha256:{'a' * 64} AS base\n"
            "FROM base AS builder\n"
            f"COPY --from=ghcr.io/astral-sh/uv:1.2.3@sha256:{'b' * 64} /uv /usr/local/bin/uv\n"
            "FROM base AS runtime\n"
        ).encode()

    def test_platform_delta_detects_source_change(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            policy, inventory, metadata = self.platform_fixture(root)
            with patch("scripts.check_image_audit.DOCS", root / "docs"):
                self.assertEqual(
                    review_platform("app", root, policy, inventory, metadata), (inventory, [])
                )
                matched, problems = review_platform("app", root, policy, set(), metadata)
                self.assertFalse(matched)
                self.assertTrue(problems)
                observed = root / "app-dpkg-sources.tsv"
                observed.write_text(observed.read_text().rstrip() + "~changed\n")
                matched, problems = review_platform("app", root, policy, inventory, metadata)
                self.assertFalse(matched)
                self.assertTrue(problems)
            delta = json.loads((root / "app-platform-delta.json").read_text())
            self.assertEqual(delta["added"][0][-1], "1~changed")
            self.assertTrue((root / "app-platform-candidate.tsv").read_text().endswith("\t\n"))

    def test_platform_delta_reports_changed_and_missing_build_inputs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            policy, inventory, metadata = self.platform_fixture(root)
            with patch("scripts.check_image_audit.DOCS", root / "docs"):
                for name in ("Dockerfile", "compose.yaml"):
                    path = root / name
                    original = path.read_bytes()
                    for value in (original + b"\nRUN unexpected\n", None):
                        if value is None:
                            path.unlink()
                        else:
                            path.write_bytes(value)
                        with redirect_stderr(io.StringIO()) as output:
                            matched, problems = review_platform(
                                "app", root, policy, inventory, metadata
                            )
                        self.assertEqual(matched, inventory)
                        self.assertEqual(problems, ["recipe or Compose changed"])
                        delta = json.loads((root / "app-platform-delta.json").read_text())
                        self.assertFalse(delta["build_inputs_match"])
                        mismatch = delta["build_input_mismatches"][0]
                        self.assertEqual(mismatch["path"], name)
                        self.assertEqual(mismatch["expected"], policy["build_inputs"]["app"][name])
                        self.assertIn(f"path={name}", output.getvalue())
                        if value is None:
                            self.assertIsNone(mismatch["observed"])
                            self.assertIn("observed=MISSING", output.getvalue())
                        else:
                            self.assertIsNotNone(mismatch["observed"])
                    path.write_bytes(original)

    def test_uv_normalizes_only_the_exact_pinned_copy(self):
        baseline = self.app_recipe()
        changed = baseline.replace(b"1.2.3", b"1.3.0").replace(b"b" * 64, b"c" * 64)
        digest, _ = platform_recipe("app", baseline, "==1.2.3")
        result, refs = platform_recipe("app", changed, "==1.3.0")
        self.assertEqual(result, digest)
        self.assertIn("uv:1.3.0@sha256:" + "c" * 64, refs["builder"])
        with self.assertRaisesRegex(ValueError, "pyproject.toml"):
            platform_recipe("app", changed, "==1.2.3")
        for invalid in (
            changed.replace(b"ghcr.io/astral-sh/uv", b"ghcr.io/other/uv"),
            changed.replace(b"/usr/local/bin/uv", b"/usr/local/bin/other"),
            changed.replace(b"@sha256:" + b"c" * 64, b""),
            changed.replace(b"c" * 64, b"F" * 64),
            changed + changed.splitlines()[2] + b"\n",
            changed.replace(b"python:", b"registry.invalid/python:"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                platform_recipe("app", invalid, "==1.3.0")
        for changed_recipe in (
            changed.replace(b"FROM base AS runtime", b"FROM other AS runtime"),
            changed.replace(b"python:3.15.3", b"python:3.15.4"),
            changed + b"RUN install-extra\n",
        ):
            self.assertNotEqual(platform_recipe("app", changed_recipe, "==1.3.0")[0], digest)

    def test_changed_index_requires_exact_amd64_and_inherited_layers(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            policy, inventory, metadata = self.platform_fixture(root)
            recipe = self.app_recipe()
            index = root / "app-base-index.json"
            entry = {
                "platform": {"os": "linux", "architecture": "amd64"},
                "digest": policy["bases"]["app"]["amd64"],
            }
            with patch("scripts.check_image_audit.DOCS", root / "docs"):
                raw = json.dumps(
                    {"schemaVersion": 2, "layers": [{"digest": "sha256:" + "e" * 64}]}
                ).encode()
                candidate = root / "app-base-manifest.json"
                candidate.write_bytes(raw)
                for manifest in (entry["digest"], "sha256:" + hashlib.sha256(raw).hexdigest()):
                    payload = {"schemaVersion": 2, "manifests": [{**entry, "digest": manifest}]}
                    index.write_text(json.dumps(payload))
                    pin = hashlib.sha256(index.read_bytes()).hexdigest().encode()
                    (root / "Dockerfile").write_bytes(recipe.replace(b"a" * 64, pin))
                    matched, problems = review_platform("app", root, policy, inventory, metadata)
                    self.assertEqual(matched, inventory)
                    expected = []
                    if manifest != entry["digest"]:
                        expected = [
                            f"AMD64 base manifest changed: {manifest}",
                            "Inherited AMD64 layer prefix changed (layer count: 1)",
                        ]
                    self.assertEqual(problems, expected)
                delta = json.loads((root / "app-platform-delta.json").read_text())
                self.assertEqual(delta["base"]["inherited_diff_ids"], metadata["DiffIDs"][:1])
                base = policy["bases"]["app"]
                base["successor"] = {
                    "index": "sha256:" + pin.decode(),
                    "amd64": manifest,
                    "layers": 1,
                    "diff_ids_sha256": fingerprint(metadata["DiffIDs"][:1]),
                }
                self.assertEqual(
                    review_platform("app", root, policy, inventory, metadata), (inventory, [])
                )
                base["successor"]["layers"] = 2
                with self.assertRaisesRegex(ValueError, "successor layer count"):
                    review_platform("app", root, policy, inventory, metadata)
                base["successor"]["layers"] = 1
                base["successor"]["diff_ids_sha256"] = fingerprint(metadata["DiffIDs"][:2])
                self.assertEqual(
                    review_platform("app", root, policy, inventory, metadata)[1],
                    ["Inherited AMD64 layer prefix changed (layer count: 1)"],
                )
                base["successor"]["diff_ids_sha256"] = fingerprint(metadata["DiffIDs"][:1])
                candidate.write_bytes(b"{}")
                with self.assertRaisesRegex(ValueError, "manifest digest"):
                    review_platform("app", root, policy, inventory, metadata)
                candidate.write_bytes(raw)
                del base["successor"]
                path = root / "Dockerfile"
                path.write_bytes(path.read_bytes().replace(b"3.15.3", b"3.15.4"))
                policy["build_inputs"]["db"] = {
                    "docker/postgres.Dockerfile": "",
                    "compose.yaml": "",
                }
                license_policy = root / "license.json"
                license_policy.write_text(json.dumps({"reviewed_platform": policy}))
                with (
                    patch("scripts.check_image_audit.LICENSE_POLICY", license_policy),
                    redirect_stdout(io.StringIO()) as stdout,
                    redirect_stderr(io.StringIO()),
                ):
                    changed = list(changed_bases())
                    self.assertEqual(stdout.getvalue(), "")
                    self.assertEqual(len(changed), 1)
                    self.assertEqual(changed[0][0], "app")
                    self.assertIn("3.15.4", changed[0][1])
                    matched, problems = review_platform("app", root, policy, inventory, metadata)
                    self.assertIn("recipe or Compose changed", problems)
                    self.assertIn(f"AMD64 base manifest changed: {manifest}", problems)
                delta = json.loads((root / "app-platform-delta.json").read_text())
                self.assertEqual(delta["base"]["inherited_diff_ids"], metadata["DiffIDs"][:1])
                index.write_text("{}")
                with self.assertRaisesRegex(ValueError, "index digest"):
                    review_platform("app", root, policy, inventory, metadata)
                index.unlink()
                with self.assertRaises(FileNotFoundError):
                    review_platform("app", root, policy, inventory, metadata)
                (root / "Dockerfile").write_bytes(recipe)
                metadata["DiffIDs"][0] = "sha256:" + "f" * 64
                with self.assertRaisesRegex(ValueError, "layer evidence"):
                    review_platform("app", root, policy, inventory, metadata)
                metadata["ImageConfig"]["rootfs"]["diff_ids"] = metadata["DiffIDs"]
                metadata["Layers"][0]["DiffID"] = metadata["DiffIDs"][0]
                matched, problems = review_platform("app", root, policy, inventory, metadata)
                self.assertEqual(matched, inventory)
                self.assertTrue(problems)
                metadata["ImageConfig"]["architecture"] = "arm64"
                with self.assertRaisesRegex(ValueError, "AMD64"):
                    review_platform("app", root, policy, inventory, metadata)

    def test_index_rejects_missing_or_ambiguous_platform(self):
        entry = {
            "platform": {"os": "linux", "architecture": "amd64"},
            "digest": "sha256:" + "a" * 64,
        }
        for manifests in ([], [entry, entry], [{**entry, "digest": "sha256:bad"}]):
            raw = json.dumps({"schemaVersion": 2, "manifests": manifests}).encode()
            with self.assertRaisesRegex(ValueError, "Linux AMD64"):
                amd64_manifest(raw, "sha256:" + hashlib.sha256(raw).hexdigest())

    def test_new_platform_package_preserves_only_reviewed_origins(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            policy, inventory, metadata = self.platform_fixture(root)
            observed = root / "app-dpkg-sources.tsv"
            observed.write_text(observed.read_text() + "new\t1\tall\tnew\t1\n")
            candidate = inventory | {("new", "1", "pkg:deb/debian/new@1?arch=all")}
            with patch("scripts.check_image_audit.DOCS", root / "docs"):
                matched, problems = review_platform("app", root, policy, candidate, metadata)
            self.assertEqual(matched, inventory)
            self.assertEqual(problems, ["platform inventory changed"])
            rows = (root / "app-platform-candidate.tsv").read_text().splitlines()
            self.assertTrue(rows[1].endswith("\tDebian main"))
            self.assertTrue(rows[2].endswith("\t"))

    def test_compare_previous_observations_without_admission(self):
        row = {"name": "demo", "version": "1", "purl": "pkg:pypi/demo@1", "declared": "MIT"}
        old = {
            "service": "app",
            "image_id": "original",
            "policy_sha256": "a" * 64,
            "observations": [row, {**row, "name": "old"}],
            "native_notices": {"observed": "old"},
            "required_notices": {},
            "private_deferrals": [],
            "blocking": [],
        }
        new = {
            **old,
            "observations": [{**row, "declared": "GPL-3.0-only"}, {**row, "name": "new"}],
            "native_notices": {"observed": "new"},
            "blocking": [["app", "demo", "1", "unapproved license expression"]],
        }
        changes = license_changes(old, new)
        self.assertEqual(changes["added"][0][0], "new")
        self.assertEqual(changes["removed"][0][0], "old")
        self.assertEqual(changes["changed"][0]["fields"], {"declared": ["MIT", "GPL-3.0-only"]})
        self.assertTrue(changes["native_notices_changed"])
        self.assertTrue(changes["blocking_changed"])
        self.assertFalse(changes["policy_changed"])
        self.assertEqual(license_changes(old, old)["changed"], [])
        for invalid in ({}, "", None):
            with self.assertRaisesRegex(ValueError, "list of license observations"):
                license_changes({**old, "observations": invalid}, new)
        mixed = {**old, "observations": [row, {**row, "version": None}]}
        self.assertEqual(license_changes(mixed, mixed)["changed"], [])
        empty = {**old, "observations": []}
        self.assertEqual(
            license_changes(empty, mixed)["added"], license_changes(mixed, empty)["removed"]
        )
        with self.assertRaisesRegex(ValueError, "same service"):
            license_changes(old, {**new, "service": "db"})
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            license_changes(old, {**new, "observations": [row, row]})

    def test_source_links_and_notice_changes_with_same_package_version(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            header = "binary_package\tbinary_version\tarchitecture\tsource_package\tsource_version"
            row = "demo\t1\tamd64\tdemo-src\t1"
            (root / "app-dpkg-sources.tsv").write_text(f"{header}\n{row}\n")
            full = root / "app-native-obligation-evidence.tsv"
            fields = f"{header}\tbuilt_using\tstatic_built_using"
            full.write_text(f"{fields}\n{row}\t\t\n")
            before = native_source_evidence(root, "app")
            full.write_text(f"{fields}\n{row}\t\tlibdemo (= 2)\n")
            after = native_source_evidence(root, "app")
            full.write_text(f"{fields}\n{row}1\t\t\n")
            with self.assertRaisesRegex(ValueError, "inconsistent native source"):
                native_source_evidence(root, "app")
        base = {
            "service": "app",
            "image_id": "original",
            "policy_sha256": "a" * 64,
            "observations": [],
            "native_notices": {},
            "required_notices": {},
            "private_deferrals": [],
            "blocking": [],
        }
        old = {**base, "native_sources": before, "notice_hashes": {"usr/demo": "a"}}
        new = {**base, "native_sources": after, "notice_hashes": {"usr/demo": "b"}}
        changes = license_changes(old, new)["evidence_changes"]
        self.assertEqual(
            changes["native_sources"]["demo:amd64"][1]["static_built_using"], "libdemo (= 2)"
        )
        self.assertEqual(changes["notice_hashes"], {"usr/demo": ["a", "b"]})
        self.assertIsNone(license_changes(base, new)["evidence_changes"]["native_sources"])

    def test_records_changed_license_on_same_package_identity(self):
        report = {
            "Results": [
                {
                    "Class": "os-pkgs",
                    "Packages": [
                        {"Name": "demo", "Version": "1", "Identifier": {"PURL": "pkg:deb/demo@1"}}
                    ],
                },
                {
                    "Class": "license",
                    "Target": "OS Packages",
                    "Licenses": [{"PkgName": "demo", "Name": "MIT", "Category": "notice"}],
                },
            ]
        }
        package = {
            "name": "demo",
            "versionInfo": "1",
            "licenseDeclared": "MIT",
            "licenseConcluded": "MIT",
            "externalRefs": [{"referenceType": "purl", "referenceLocator": "pkg:deb/demo@1"}],
        }
        policy = {"allowed_expressions": ["MIT"]}
        observed = []
        _, failures = classify_licenses(
            "app", report, {"packages": [package]}, policy, evidence=observed
        )
        self.assertFalse(failures)
        self.assertEqual(observed[0]["scanner"], [("MIT", "notice")])
        package["licenseDeclared"] = "GPL-3.0-only"
        _, failures = classify_licenses(
            "app", report, {"packages": [package]}, policy, evidence=observed
        )
        self.assertTrue(failures)
        self.assertEqual(observed[-1]["declared"], "GPL-3.0-only")

    def test_native_notice_fingerprint_tracks_paths_and_bytes_not_tar_order(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "notices.tar"

            def notices(entries):
                with tarfile.open(archive, "w") as tar:
                    for name, data in entries:
                        member = tarfile.TarInfo(name)
                        member.size = len(data)
                        tar.addfile(member, io.BytesIO(data))
                return verify_notices(archive, {})

            entries = [("usr/share/doc/a/copyright", b"a"), ("usr/share/doc/b/copyright", b"b")]
            baseline = notices(entries)
            self.assertEqual(baseline, notices(reversed(entries)))
            self.assertNotEqual(baseline, notices(entries[:1]))
            self.assertNotEqual(baseline, notices([entries[0], (entries[1][0], b"changed")]))
            with self.assertRaisesRegex(ValueError, "invalid required notice"):
                notices(entries + entries[:1])

    def test_gosu_builder_digest_requires_identical_executable(self):
        recipe = (
            f"FROM golang:1.27.5-trixie@sha256:{'a' * 64} AS gosu-builder\n"
            f"FROM postgres:19.0-trixie@sha256:{'b' * 64}\n"
            "COPY --from=gosu-builder /out/gosu /usr/local/bin/gosu\n"
        ).encode()
        digest, refs = platform_recipe("db", recipe)
        updated, pins = platform_recipe("db", recipe.replace(b"a" * 64, b"c" * 64))
        self.assertEqual(digest, updated)
        self.assertNotEqual(refs["builder"], pins["builder"])
        self.assertEqual(refs["base"], pins["base"])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "db-gosu.sha256"
            reviewed = {"sha256": "a" * 64}
            with self.assertRaises(FileNotFoundError):
                review_gosu(root, reviewed)
            for letter in ("a", "b"):
                path.write_text(f"{letter * 64}  /usr/local/bin/gosu\n")
                self.assertEqual(review_gosu(root, reviewed)["match"], letter == "a")
            path.write_text(f"{'a' * 64}  /usr/local/bin/other\n")
            with self.assertRaisesRegex(ValueError, "gosu executable"):
                review_gosu(root, reviewed)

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
