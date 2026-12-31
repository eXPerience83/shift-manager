"""Run approved visit privacy operations from restricted operator access."""

import json
import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import DatabaseError
from django.utils.dateparse import parse_datetime

from shift_manager.accounts.models import Location, Organization
from shift_manager.accounts.recovery import cutover_current
from shift_manager.queue import privacy_journal, retention
from shift_manager.queue.service import expire_unserved_batch

MAX_CORRECTION_BYTES = 16_384


def _read_correction(path):
    try:
        privacy_journal.private_parent(path)
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path, flags), "rb") as source:
            metadata = os.fstat(source.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
                raise CommandError("Use a private regular file for the correction.")
            data = source.read(MAX_CORRECTION_BYTES + 1)
        if len(data) > MAX_CORRECTION_BYTES:
            raise CommandError("The correction file exceeds the supported size.")
        return json.loads(data)
    except OSError, ValueError, RecursionError:
        raise CommandError("Cannot read a valid private JSON correction file.") from None


def _write_copy(path, copy):
    try:
        privacy_journal.private_parent(path)
        with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8") as staged:
            json.dump(copy, staged, cls=DjangoJSONEncoder, ensure_ascii=False)
            staged.write("\n")
            staged.flush()
            os.fsync(staged.fileno())
            os.link(staged.name, path)
    except OSError as error:
        raise CommandError(
            "Cannot create the private copy. Existing files are preserved."
        ) from error


class Command(BaseCommand):
    help = "Preview visit expiry, apply approved privacy operations, or replay a privacy journal."

    def add_arguments(self, parser):
        verbs = parser.add_subparsers(dest="action", required=True)
        verbs.add_parser("initialize-journal")
        verbs.add_parser("journal-status")
        replay = verbs.add_parser("replay")
        replay.add_argument("--expected-revision", required=True, type=int)
        replay.add_argument("--expected-journal")
        verbs.add_parser("expire-daily")
        for name in ("expire", "expire-tasks"):
            expire = verbs.add_parser(name)
            expire.add_argument("organization", type=int)
            expire.add_argument("--apply", action="store_true")
            expire.add_argument("--expected-months", type=int)
            expire.add_argument("--cutoff")
        for action in ("restrict", "release", "block", "erase", "access", "rectify"):
            operation = verbs.add_parser(action)
            operation.add_argument("organization", type=int)
            operation.add_argument("entry", type=int)
            operation.add_argument("--task", action="store_true")
            if action == "access":
                operation.add_argument("--output", required=True, type=Path)
            elif action == "rectify":
                operation.add_argument("--input", required=True, type=Path)
            elif action == "erase":
                operation.add_argument("--dispose-block", action="store_true")

    def handle(self, *args, **options):
        action = options["action"]
        try:
            if action not in ("initialize-journal", "journal-status", "replay") and (
                not cutover_current()
                or (settings.RECOVERY_PROFILE == "protected" and not privacy_journal.current())
            ):
                raise CommandError("Complete protected recovery before running privacy operations.")
            if action == "initialize-journal":
                privacy_journal.initialize()
                self.stdout.write("Initialized the independent privacy journal.")
            elif action == "journal-status":
                with privacy_journal.journal() as db:
                    identity, revision = privacy_journal.head(db)
                    self.stdout.write(f"Privacy journal: {identity}\nCurrent revision: {revision}.")
            elif action == "replay":
                revision = retention.replay(
                    options["expected_revision"], options["expected_journal"]
                )
                self.stdout.write(f"Applied privacy journal through revision {revision}.")
            elif action == "expire-daily":
                for organization_id, months, cutoff, count, tasks in retention.expire_daily():
                    self._report("Applied", organization_id, months, cutoff, count)
                    self.stdout.write(f"Standalone tasks expired: {tasks}.")
                expired = 0
                for location_id in Location.objects.order_by("pk").values_list("pk", flat=True):
                    while changed := expire_unserved_batch(location_id):
                        expired += changed
                self.stdout.write(f"Unserved tickets expired: {expired}.")
            else:
                organization = Organization.objects.get(pk=options["organization"])
                if action in ("expire", "expire-tasks"):
                    apply = options["apply"]
                    cutoff = self._cutoff(options["cutoff"])
                    if apply and cutoff is None:
                        raise CommandError(
                            "Use --cutoff from the reviewed preview to apply expiry."
                        )
                    months, cutoff, count = retention.expire(
                        organization,
                        apply=apply,
                        expected_months=options["expected_months"],
                        cutoff=cutoff,
                        tasks=action == "expire-tasks",
                    )
                    label = "Applied" if apply else "Preview"
                    if action == "expire-tasks":
                        label = f"{label} standalone tasks"
                    self._report(label, organization.pk, months, cutoff, count)
                elif action == "access":
                    access = retention.access_task if options["task"] else retention.access
                    _write_copy(options["output"], access(organization, options["entry"]))
                else:
                    proposed = _read_correction(options["input"]) if action == "rectify" else None
                    protect = retention.protect_task if options["task"] else retention.protect
                    outcome = protect(
                        organization,
                        options["entry"],
                        action,
                        proposed=proposed,
                        dispose_block=options.get("dispose_block", False),
                    )
                    self.stdout.write(f"{action}: {outcome}")
        except Organization.DoesNotExist as error:
            raise CommandError("No matching organization.") from error
        except privacy_journal.JournalError as error:
            raise CommandError(str(error)) from None
        except DatabaseError:
            raise CommandError("The visit privacy operation failed at the database.") from None

    def _report(self, label, organization_id, months, cutoff, count):
        self.stdout.write(
            f"{label}: organization={organization_id} months={months} "
            f"cutoff={cutoff.isoformat()} count={count}"
        )

    @staticmethod
    def _cutoff(value):
        if value is None:
            return None
        try:
            cutoff = parse_datetime(value)
        except ValueError:
            cutoff = None
        if cutoff is None:
            raise CommandError("Enter an ISO-8601 cutoff from the preview.")
        return cutoff
