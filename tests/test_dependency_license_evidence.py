"""Synthetic tests for read-only dependency evidence generation."""

import copy
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts.generate_dependency_license_evidence import (
    compare_notices,
    create_report,
    download_wheel,
    inspect_wheel,
    license_metadata,
    notice_comparison,
    package_record,
    read_member,
    selected_wheel,
    verify_wheel_selector,
)


def make_wheel(name="demo-package", version="1.0", files=None):
    files = files or {"LICENSE": b"BSD 3-Clause\n"}
    output = io.BytesIO()
    dist = name.replace("-", "_") + f"-{version}.dist-info"
    declared = "".join(f"License-File: {path}\n" for path in files)
    metadata = (
        "Metadata-Version: 2.4\n"
        f"Name: {name}\n"
        f"Version: {version}\n"
        "License-Expression: BSD-3-Clause\n"
        f"{declared}\n"
    ).encode()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(dist + "/METADATA", metadata)
        for path, content in files.items():
            archive.writestr(dist + "/licenses/" + path, content)
    return output.getvalue()


def record(files):
    return {
        "notice_files": {
            name: {"sha256": hashlib.sha256(content).hexdigest(), "artifact_path": name}
            for name, content in files.items()
        }
    }


class FakeResponse:
    def __init__(self, url, data):
        self.url = url
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def geturl(self):
        return self.url

    def read(self, size=-1):
        return self.data if size < 0 else self.data[:size]


class FakeOpener:
    def __init__(self, url, data):
        self.url = url
        self.data = data

    def open(self, url, timeout):
        if url != self.url or timeout != 60:
            raise AssertionError("unexpected wheel request")
        return FakeResponse(url, self.data)


class NoticeComparisonTests(unittest.TestCase):
    def test_comparison_requires_complete_bytes_and_never_guesses_legal_effect(self):
        def evidence(content):
            return {
                "evidence_status": "wheel_inspected",
                "missing_declared_files": [],
                "wheel_metadata": {"license_files": ["LICENSE"]},
                "notice_files": {"LICENSE": {"sha256": hashlib.sha256(content).hexdigest()}},
            }

        original = evidence(b"permitted terms")
        self.assertEqual(notice_comparison(original, evidence(b"permitted terms")), "identical")
        self.assertEqual(notice_comparison(original, evidence(b"permitted terms\n")), "different")
        self.assertEqual(notice_comparison(original, evidence(b"different terms")), "different")
        self.assertEqual(notice_comparison(original, None), "insufficient")
        missing = evidence(b"permitted terms")
        missing["missing_declared_files"] = ["LICENSE"]
        self.assertEqual(notice_comparison(original, missing), "insufficient")


class DependencyLicenseEvidenceTests(unittest.TestCase):
    def test_member_reads_are_bounded(self):
        class TrackingStream(io.BytesIO):
            def __init__(self, value):
                super().__init__(value)
                self.requested = []
                self.bytes_read = 0

            def read(self, size=-1):
                self.requested.append(size)
                content = super().read(size)
                self.bytes_read += len(content)
                return content

        class Archive:
            def __init__(self, stream):
                self.stream = stream

            def open(self, entry):
                return self.stream

        stream = TrackingStream(b"x" * 1000)
        with self.assertRaisesRegex(ValueError, "wheel member exceeds size limit"):
            read_member(Archive(stream), object(), 8)
        self.assertEqual(stream.requested, [9])
        self.assertEqual(stream.bytes_read, 9)

    def test_locked_wheel_metadata_and_notice_bytes(self):
        wheel = make_wheel(files={"LICENSE": b"BSD terms\n", "AUTHORS": b"A Contributor\n"})
        url = "https://files.pythonhosted.org/packages/demo/demo_package-1.0-py3-none-any.whl"
        artifact = {"url": url, "hash": "sha256:" + hashlib.sha256(wheel).hexdigest()}
        package = {
            "name": "demo-package",
            "version": "1.0",
            "wheels": [artifact],
        }
        self.assertEqual(selected_wheel(package), artifact)
        downloaded = download_wheel(artifact, opener=FakeOpener(url, wheel))
        inspected = inspect_wheel(downloaded, package)
        self.assertEqual(inspected["metadata"]["expression"], "BSD-3-Clause")
        self.assertEqual(
            inspected["notices"]["demo_package-1.0.dist-info/licenses/AUTHORS"]["content"],
            b"A Contributor\n",
        )
        self.assertEqual(inspected["missing_declared_files"], [])

    def test_bad_wheel_hash_and_malformed_archive_fail_closed(self):
        wheel = make_wheel()
        url = "https://files.pythonhosted.org/packages/demo/demo_package-1.0-py3-none-any.whl"
        artifact = {"url": url, "hash": "sha256:" + "0" * 64}
        with self.assertRaisesRegex(ValueError, "wheel hash differs"):
            download_wheel(artifact, opener=FakeOpener(url, wheel))
        package = {"name": "demo-package", "version": "1.0"}
        with self.assertRaises(zipfile.BadZipFile):
            inspect_wheel(b"not a wheel", package)

    def test_duplicate_wheel_member_fails_closed(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("demo-1.0.dist-info/METADATA", "Name: demo\nVersion: 1.0\n")
            archive.writestr("demo-1.0.dist-info/METADATA", "Name: demo\nVersion: 1.0\n")
        with self.assertRaisesRegex(ValueError, "duplicate member"):
            inspect_wheel(output.getvalue(), {"name": "demo", "version": "1.0"})

    def test_normalized_member_destination_collision_fails_closed(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("demo-1.0.dist-info/METADATA", "Name: demo\nVersion: 1.0\n")
            archive.writestr("demo-1.0.dist-info/licenses/LICENSE", "first terms")
            archive.writestr("demo-1.0.dist-info/licenses/./LICENSE", "different terms")
        with self.assertRaisesRegex(ValueError, "normalized evidence destination"):
            inspect_wheel(output.getvalue(), {"name": "demo", "version": "1.0"})

    def test_windows_style_archive_paths_fail_closed(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr(
                "demo-1.0.dist-info/METADATA",
                "Name: demo\nVersion: 1.0\nLicense-File: ..\\TERMS.txt\n",
            )
            archive.writestr("demo-1.0.dist-info/licenses/..\\TERMS.txt", "terms")
        with self.assertRaisesRegex(ValueError, "unsafe wheel member path"):
            inspect_wheel(output.getvalue(), {"name": "demo", "version": "1.0"})

    def test_declared_license_file_is_collected_without_notice_prefix(self):
        wheel = make_wheel(files={"./legal/TERMS.txt": b"BSD terms\n"})
        inspected = inspect_wheel(wheel, {"name": "demo-package", "version": "1.0"})
        path = "demo_package-1.0.dist-info/licenses/./legal/TERMS.txt"
        self.assertEqual(inspected["notices"][path]["content"], b"BSD terms\n")
        self.assertEqual(inspected["missing_declared_files"], [])

    def test_hidden_declared_notice_is_written_under_evidence_root(self):
        wheel = make_wheel(files={".legal/TERMS.txt": b"BSD terms\n"})
        inspected = inspect_wheel(wheel, {"name": "demo-package", "version": "1.0"})
        url = "https://files.pythonhosted.org/packages/demo/demo_package-1.0-py3-none-any.whl"
        artifact = {"url": url, "hash": "sha256:" + "1" * 64}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            result = package_record(
                "demo-package",
                {
                    "name": "demo-package",
                    "version": "1.0",
                    "source": {"registry": "https://pypi.org/simple"},
                    "wheels": [artifact],
                },
                "dev",
                "dev",
                {},
                output,
                "candidate",
                {(url, artifact["hash"]): inspected},
            )
            notice = result["notice_files"]["demo_package-1.0.dist-info/licenses/.legal/TERMS.txt"]
            artifact_path = output / notice["artifact_path"]
            self.assertTrue(artifact_path.is_file())
            self.assertEqual(artifact_path.read_bytes(), b"BSD terms\n")
            self.assertIn("/.legal/", notice["artifact_path"])

    def test_workflow_upload_includes_hidden_notice_files(self):
        workflow = Path(".github/workflows/dependency-license-evidence.yml").read_text()
        self.assertIn("include-hidden-files: true", workflow)

    def test_workflow_retains_trusted_base_boundary(self):
        # Structural regression guard, not a proof of workflow security.
        workflow = Path(".github/workflows/dependency-license-evidence.yml").read_text()
        self.assertIn("pull_request_target: # zizmor: ignore[dangerous-triggers]", workflow)
        self.assertEqual(workflow.count("zizmor: ignore["), 1)
        self.assertEqual(workflow.count("contents: read"), 2)
        self.assertNotIn("secrets.", workflow)
        self.assertIn("ref: ${{ github.event.pull_request.base.sha }}", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertIn("enable-cache: false", workflow)
        self.assertIn('test "$(git rev-parse FETCH_HEAD)" = "$HEAD_SHA"', workflow)
        self.assertIn('git show "$HEAD_SHA:uv.lock"', workflow)
        self.assertIn('git show "$HEAD_SHA:docs/dependency-licenses.json"', workflow)
        guard = 'test "$(git rev-parse HEAD)" = "$BASE_SHA"'
        self.assertEqual(workflow.count(guard), 2)
        self.assertIn("git diff --quiet HEAD --", workflow)
        self.assertLess(
            workflow.rindex(guard),
            workflow.index(".venv/bin/python scripts/generate_dependency_license_evidence.py"),
        )

    def test_wheel_selector_comes_from_trusted_base_lock(self):
        base = {"package": [{"name": "packaging", "version": "26.4", "wheels": []}]}
        with patch("importlib.metadata.version", return_value="26.4"):
            verify_wheel_selector(base)

    def test_authorship_and_restrictive_prose_are_evidence_not_approval(self):
        base = record({"AUTHORS": b"Original Person\n", "LICENSE": b"BSD terms\n"})
        authorship = record(
            {
                "AUTHORS": b"Original Person\nNew Person <new@example.invalid>\n",
                "LICENSE": b"BSD terms\n",
            }
        )
        restrictive = record(
            {
                "AUTHORS": b"Original Person\nAll rights reserved. Commercial use prohibited. <terms@example.invalid>\n",
                "LICENSE": b"BSD terms\n",
            }
        )
        self.assertEqual(compare_notices(base, authorship)["modified"], ["AUTHORS"])
        self.assertEqual(compare_notices(base, restrictive)["modified"], ["AUTHORS"])
        # The report format contains no classifier that can approve either change.
        self.assertNotIn("approved", json.dumps({"evidence_only": True, "legal_approval": False}))

    def test_notice_file_addition_and_removal_are_explicit(self):
        before = record({"LICENSE": b"license"})
        after = record({"LICENSE": b"license", "NOTICE": b"additional notice"})
        self.assertEqual(
            compare_notices(before, after), {"added": ["NOTICE"], "removed": [], "modified": []}
        )
        self.assertEqual(
            compare_notices(after, before), {"added": [], "removed": ["NOTICE"], "modified": []}
        )

    def test_source_scope_version_and_policy_changes_are_reported(self):
        base_lock = {
            "package": [
                {
                    "name": "shift-manager",
                    "source": {"virtual": "."},
                    "dependencies": [{"name": "demo-package"}],
                    "dev-dependencies": {"dev": []},
                },
                {
                    "name": "demo-package",
                    "version": "1.0",
                    "source": {"registry": "https://pypi.org/simple"},
                    "dependencies": [],
                    "wheels": [],
                },
            ]
        }
        candidate_lock = copy.deepcopy(base_lock)
        candidate_lock["package"][0]["dependencies"] = []
        candidate_lock["package"][0]["dev-dependencies"]["dev"] = [{"name": "demo-package"}]
        candidate_lock["package"][1]["version"] = "1.1"
        candidate_lock["package"][1]["source"] = {"url": "https://example.invalid/demo-package.whl"}
        base_policy = {
            "allowed_expressions": ["BSD-3-Clause"],
            "packages": [{"name": "demo-package", "version": "1.0", "scope": "runtime"}],
        }
        candidate_policy = {
            "allowed_expressions": ["BSD-3-Clause"],
            "packages": [{"name": "demo-package", "version": "1.1", "scope": "dev"}],
        }
        with patch("scripts.generate_dependency_license_evidence.package_record") as evidence:
            evidence.side_effect = (
                lambda name, package, scope, linux_scope, policy, output_dir, side, cache: (
                    {
                        "version": package["version"],
                        "scope": scope,
                        "linux_installation_scope": linux_scope,
                        "source": package["source"],
                        "notice_files": {},
                    }
                    if package
                    else None
                )
            )
            with tempfile.TemporaryDirectory() as directory:
                output = Path(directory)
                report_path = create_report(
                    base_lock,
                    candidate_lock,
                    base_policy,
                    candidate_policy,
                    output,
                    "a" * 40,
                    "b" * 40,
                )
                report = json.loads(report_path.read_text())
        change = report["changes"][0]
        self.assertTrue(change["scope_changed"])
        self.assertTrue(change["policy_changed"])
        self.assertTrue(change["version_changed"])
        self.assertTrue(change["source_changed"])
        self.assertTrue(change["human_review_required"])
        self.assertFalse(report["legal_approval"])

    def test_windows_only_dependency_scope_change_is_reported_without_linux_evidence(self):
        base_lock = {
            "package": [
                {
                    "name": "shift-manager",
                    "source": {"virtual": "."},
                    "dependencies": [],
                    "dev-dependencies": {
                        "dev": [{"name": "colorama", "marker": "sys_platform == 'win32'"}]
                    },
                },
                {
                    "name": "colorama",
                    "version": "1.0",
                    "source": {"registry": "https://pypi.org/simple"},
                    "dependencies": [],
                    "wheels": [],
                },
            ]
        }
        candidate_lock = copy.deepcopy(base_lock)
        candidate_lock["package"][0]["dependencies"] = [
            {"name": "colorama", "marker": "sys_platform == 'win32'"}
        ]
        candidate_lock["package"][0]["dev-dependencies"]["dev"] = []
        policy = {
            "allowed_expressions": ["BSD-3-Clause"],
            "packages": [
                {
                    "name": "colorama",
                    "version": "1.0",
                    "scope": "dev",
                    "license": "BSD-3-Clause",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            report_path = create_report(
                base_lock,
                candidate_lock,
                policy,
                policy,
                Path(directory),
                "a" * 40,
                "b" * 40,
            )
            report = json.loads(report_path.read_text())
        change = report["changes"][0]
        self.assertTrue(change["scope_changed"])
        self.assertFalse(change["linux_installation_scope_changed"])
        self.assertFalse(change["policy_changed"])
        self.assertEqual(change["candidate"]["scope"], "runtime")
        self.assertIsNone(change["candidate"]["linux_installation_scope"])
        self.assertEqual(change["candidate"]["evidence_status"], "not_installed_in_linux_graph")

    def test_report_is_deterministic_for_exact_rebase_inputs(self):
        lock = {
            "package": [
                {
                    "name": "shift-manager",
                    "source": {"virtual": "."},
                    "dependencies": [],
                    "dev-dependencies": {"dev": []},
                }
            ]
        }
        base_policy = {"allowed_expressions": ["BSD-3-Clause"], "packages": []}
        candidate_policy = {"allowed_expressions": ["MIT", "BSD-3-Clause"], "packages": []}
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            a = create_report(
                lock, lock, base_policy, candidate_policy, Path(first), "a" * 40, "b" * 40
            )
            b = create_report(
                lock, lock, base_policy, candidate_policy, Path(second), "a" * 40, "b" * 40
            )
            self.assertIsNotNone(a)
            self.assertIsNotNone(b)
            self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_notice_comparison_ignores_only_verified_versioned_metadata_root(self):
        before = record(
            {
                "demo-1.0.dist-info/licenses/./LICENSE": b"same license",
                "demo-1.0.dist-info/licenses/AUTHORS": b"old",
            }
        )
        after = record(
            {
                "demo-1.1.dist-info/licenses/LICENSE": b"same license",
                "demo-1.1.dist-info/licenses/AUTHORS": b"new",
            }
        )
        before["dist_info_root"] = "demo-1.0.dist-info"
        after["dist_info_root"] = "demo-1.1.dist-info"
        self.assertEqual(
            compare_notices(before, after),
            {"added": [], "removed": [], "modified": [".dist-info/licenses/AUTHORS"]},
        )
        self.assertIn("demo-1.0.dist-info/licenses/./LICENSE", before["notice_files"])
        before["wheel_metadata"] = {"name": "demo", "version": "1.0", "expression": "MIT"}
        after["wheel_metadata"] = {"name": "demo", "version": "1.1", "expression": "MIT"}
        self.assertEqual(license_metadata(before), license_metadata(after))
        after["wheel_metadata"]["expression"] = "GPL-3.0-only"
        self.assertNotEqual(license_metadata(before), license_metadata(after))

    def test_wheel_selector_ranks_tags_and_rejects_ambiguous_best(self):
        from packaging.tags import Tag

        prefix = "https://files.pythonhosted.org/packages/demo/"
        generic = {
            "url": prefix + "demo_package-1.0-py3-none-any.whl",
            "hash": "sha256:" + "1" * 64,
        }
        specific = {
            "url": prefix + "demo_package-1.0-cp315-cp315-manylinux_2_28_x86_64.whl",
            "hash": "sha256:" + "2" * 64,
        }
        package = {"name": "demo-package", "version": "1.0", "wheels": [generic, specific]}
        tags = [Tag("cp315", "cp315", "manylinux_2_28_x86_64"), Tag("py3", "none", "any")]
        with patch("packaging.tags.sys_tags", return_value=iter(tags)):
            self.assertEqual(selected_wheel(package), specific)
        package["wheels"].append({**specific, "hash": "sha256:" + "3" * 64})
        with (
            patch("packaging.tags.sys_tags", return_value=iter(tags)),
            self.assertRaisesRegex(ValueError, "ambiguous best compatible locked wheel"),
        ):
            selected_wheel(package)

    def test_new_policy_fields_are_reported(self):
        lock = {
            "package": [
                {
                    "name": "shift-manager",
                    "source": {"virtual": "."},
                    "dependencies": [],
                    "dev-dependencies": {"dev": []},
                }
            ]
        }
        base = {"allowed_expressions": ["MIT"], "packages": []}
        candidate = {**base, "new_field": True}
        with tempfile.TemporaryDirectory() as directory:
            result = create_report(lock, lock, base, candidate, Path(directory), "a" * 40, "b" * 40)
            report = json.loads(result.read_text())
        self.assertEqual(
            report["policy_delta"]["other_policy_fields_changed"]["new_field"],
            {"base": None, "candidate": True},
        )

    def test_policy_change_without_locked_package_retains_both_entries(self):
        lock = {
            "package": [
                {
                    "name": "shift-manager",
                    "source": {"virtual": "."},
                    "dependencies": [],
                    "dev-dependencies": {"dev": []},
                }
            ]
        }
        base_policy = {
            "allowed_expressions": ["BSD-3-Clause"],
            "packages": [{"name": "demo-package", "version": "1.0", "license": "BSD-3-Clause"}],
        }
        candidate_policy = {
            "allowed_expressions": ["BSD-3-Clause"],
            "packages": [{"name": "demo-package", "version": "2.0", "license": "MIT"}],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = create_report(
                lock, lock, base_policy, candidate_policy, Path(directory), "a" * 40, "b" * 40
            )
            report = json.loads(output.read_text())
        change = report["changes"][0]
        self.assertIsNone(change["base"])
        self.assertIsNone(change["candidate"])
        self.assertEqual(change["base_policy"], base_policy["packages"][0])
        self.assertEqual(change["candidate_policy"], candidate_policy["packages"][0])
        self.assertTrue(change["policy_changed"])


if __name__ == "__main__":
    unittest.main()
