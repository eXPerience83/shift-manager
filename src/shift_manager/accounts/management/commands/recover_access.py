"""Capture and reconcile the minimum security reference for an isolated restore."""

import json
import os
import re
import stat
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from shift_manager.accounts import recovery
from shift_manager.queue.privacy_journal import JournalError, private_parent

MAX_REFERENCE_BYTES = 16 * 1024 * 1024


def _write(path, data):
    if len(data) > MAX_REFERENCE_BYTES:
        raise CommandError("The recovery reference exceeds the supported size.")
    private_parent(path)
    published = False
    try:
        with NamedTemporaryFile(dir=path.parent) as staged:
            staged.write(data)
            staged.flush()
            os.fsync(staged.fileno())
            os.link(staged.name, path)
            published = True
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError:
        if published:
            raise CommandError(
                "The reference was written but durability is unconfirmed. "
                "Keep that file and capture to a new private path."
            ) from None
        raise


def _read(path):
    private_parent(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        metadata = os.fstat(source.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
            raise CommandError("Use a private regular file for the recovery reference.")
        data = source.read(MAX_REFERENCE_BYTES + 1)
    if len(data) > MAX_REFERENCE_BYTES:
        raise CommandError("The recovery reference exceeds the supported size.")
    return data


class Command(BaseCommand):
    help = "Capture a current security reference or apply it to a verified offline restore."

    def add_arguments(self, parser):
        verbs = parser.add_subparsers(dest="action", required=True)
        capture = verbs.add_parser("capture")
        capture.add_argument("--recovery-id", required=True)
        capture.add_argument("--output", required=True, type=Path)
        capture.add_argument("--initialize", action="store_true")
        apply = verbs.add_parser("apply")
        apply.add_argument("--input", required=True, type=Path)
        apply.add_argument("--expected-sha256", required=True)
        apply.add_argument("--isolated", required=True, action="store_true")

    def handle(self, *args, **options):
        try:
            if options["action"] == "capture":
                data = json.dumps(
                    recovery.capture(options["recovery_id"], initialize=options["initialize"]),
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode()
                _write(options["output"], data)
                self.stdout.write(f"Recovery reference SHA-256: {sha256(data).hexdigest()}")
                return

            expected = options["expected_sha256"]
            if re.fullmatch(r"[a-f0-9]{64}", expected) is None:
                raise CommandError("Supply the independently verified reference SHA-256.")
            data = _read(options["input"])
            if sha256(data).hexdigest() != expected:
                raise CommandError("The reference does not match the confirmed SHA-256.")
            result = recovery.reconcile(json.loads(data), expected)
        except (JournalError, recovery.RecoveryError) as error:
            raise CommandError(str(error)) from None
        except DatabaseError as error:
            sqlstate = getattr(error.__cause__, "sqlstate", "")
            if not isinstance(sqlstate, str) or re.fullmatch(r"[A-Z0-9]{5}", sqlstate) is None:
                sqlstate = "unknown"
            raise CommandError(f"Recovery failed at PostgreSQL (SQLSTATE {sqlstate}).") from None
        except OSError, KeyError, TypeError, ValueError, RecursionError:
            raise CommandError("Recovery failed. Verify the private reference file.") from None
        if result is None:
            self.stdout.write("This recovery is already reconciled.")
        else:
            active, passwords, factors = result
            self.stdout.write(
                f"Recovery reconciled: active={active} password_resets={passwords} "
                f"factor_enrollments={factors}. Restored sessions invalidated."
            )
