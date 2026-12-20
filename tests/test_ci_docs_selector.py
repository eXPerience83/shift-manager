import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from scripts.check_ci_image_policy import current_policy

SPEC = importlib.util.spec_from_file_location(
    "selector", Path(__file__).resolve().parents[1] / "scripts/classify_ci_docs.py"
)
selector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(selector)


class SelectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.getcwd()
        os.chdir(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "synthetic@example.invalid")
        self.git("config", "user.name", "Synthetic")
        for path in selector.ELIGIBLE:
            p = Path(os.fsdecode(path))
            p.parent.mkdir(exist_ok=True)
            p.write_text("before\n")
        Path("source").write_text("before\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL).decode().strip()  # noqa: S603, S607 -- synthetic Git repository

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "change")
        return self.git("rev-parse", "HEAD")

    def test_each_and_multiple_docs(self):
        for path in selector.ELIGIBLE:
            self.git("reset", "--hard", self.base)
            p = Path(os.fsdecode(path))
            p.write_text("after\n")
            head = self.commit()
            self.assertEqual(selector.classify("pull_request", self.base, head), "light")
        self.git("reset", "--hard", self.base)
        for path in selector.ELIGIBLE:
            Path(os.fsdecode(path)).write_text("after\n")
        head = self.commit()
        self.assertEqual(selector.classify("pull_request", self.base, head), "light")

    def test_unknown_mixed_and_difficult_name(self):
        Path("docs/USER_GUIDE.md").write_text("after")
        Path("strange\nname").write_text("x")
        head = self.commit()
        self.assertEqual(selector.classify("pull_request", self.base, head), "full")

    def test_delete_rename_and_mode(self):
        p = Path("docs/USER_GUIDE.md")
        p.unlink()
        head = self.commit()
        self.assertEqual(selector.classify("pull_request", self.base, head), "full")
        self.git("reset", "--hard", self.base)
        p.rename("docs/OTHER.md")
        head = self.commit()
        self.assertEqual(selector.classify("pull_request", self.base, head), "full")
        self.git("reset", "--hard", self.base)
        p.chmod(0o755)
        head = self.commit()
        self.assertEqual(selector.classify("pull_request", self.base, head), "full")

    def test_non_document_inputs_and_classifier(self):
        for path in (
            "src/app.py",
            "tests/fixture",
            ".github/workflows/ci.yml",
            "scripts/classify_ci_docs.py",
            "uv.lock",
            "Dockerfile",
            "docs/THIRD_PARTY.md",
            "CHANGELOG.md",
            "locale/es.po",
        ):
            with self.subTest(path=path):
                self.git("reset", "--hard", self.base)
                self.git("clean", "-fdq")
                p = Path(path)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("change")
                head = self.commit()
                self.assertEqual(selector.classify("pull_request", self.base, head), "full")

    def test_symlink_and_reverse_history(self):
        p = Path("docs/USER_GUIDE.md")
        p.unlink()
        p.symlink_to("../source")
        head = self.commit()
        self.assertEqual(selector.classify("pull_request", self.base, head), "full")
        self.assertEqual(selector.classify("pull_request", head, self.base), "full")

    def test_malformed_git_output(self):
        with (
            mock.patch.object(
                selector.subprocess, "check_output", side_effect=[self.base.encode(), b"invalid\0"]
            ),
            mock.patch.object(selector.subprocess, "run"),
        ):
            self.assertEqual(selector.classify("pull_request", self.base, self.base), "full")

    def test_fail_closed(self):
        for event in ("push", "schedule", "workflow_dispatch", "unknown"):
            self.assertEqual(selector.classify(event, self.base, self.base), "full")
        self.assertEqual(selector.classify("pull_request", self.base, self.base), "full")
        self.assertEqual(selector.classify("pull_request", "bad", self.base), "full")
        self.assertEqual(selector.classify("pull_request", "0" * 40, self.base), "full")
        with mock.patch.object(selector.subprocess, "check_output", side_effect=OSError):
            self.assertEqual(selector.classify("pull_request", self.base, self.base), "full")


class ImagePolicyTests(unittest.TestCase):
    def test_policy_validity_and_utc_expiry(self):
        policy = {
            "scope": "private-synthetic-ci",
            "approved_on": "2030-01-01",
            "expires_on": "2030-01-31",
            "os": {"Family": "debian", "Name": "test"},
            "architecture": "amd64",
            "entries": [
                {
                    "id": "CVE-test",
                    "rationale": "test",
                    "reference": "test",
                    "matches": [
                        {"service": "app", "package": "test", "version": "1", "severity": "HIGH"}
                    ],
                }
            ],
        }
        expiry = datetime(2030, 1, 31, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            self.assertFalse(current_policy(path, expiry - timedelta(seconds=1)))
            path.write_text(json.dumps(policy))
            self.assertTrue(current_policy(path, expiry - timedelta(seconds=1)))
            self.assertTrue(
                current_policy(
                    path, (expiry - timedelta(seconds=1)).astimezone(timezone(timedelta(hours=3)))
                )
            )
            self.assertFalse(current_policy(path, expiry))
            self.assertFalse(current_policy(path, expiry + timedelta(days=1)))
            self.assertFalse(current_policy(path, expiry.replace(tzinfo=None)))
            policy["scope"] = "invalid"
            path.write_text(json.dumps(policy))
            self.assertFalse(current_policy(path, expiry - timedelta(seconds=1)))
            policy["scope"] = "private-synthetic-ci"
            policy["entries"] = []
            path.write_text(json.dumps(policy))
            self.assertFalse(current_policy(path, expiry - timedelta(seconds=1)))
            path.write_text("{invalid")
            self.assertFalse(current_policy(path, expiry - timedelta(seconds=1)))


if __name__ == "__main__":
    unittest.main()
