"""Durable privacy markers stored outside the application's backup boundary."""

import json
import os
import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from shift_manager.queue.models import VisitPrivacyCheckpoint


class JournalError(Exception):
    pass


OPERATIONS_SCHEMA = """
    CREATE TABLE privacy_operations (
        revision INTEGER PRIMARY KEY,
        organization INTEGER NOT NULL,
        entry INTEGER NOT NULL,
        arrived_at TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('restrict', 'block', 'erase', 'rectify', 'release')),
        payload BLOB
    )
"""
OPERATIONS_INDEX = """
    CREATE INDEX privacy_operations_visit
    ON privacy_operations (organization, entry, arrived_at, action, revision)
"""


def private_parent(path):
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o077:
        raise JournalError("Use a private directory for privacy files.")


def _journal_path():
    path = Path(settings.VISIT_PRIVACY_JOURNAL)
    if not path.is_absolute():
        raise JournalError("Configure an absolute path for the privacy journal.")
    private_parent(path)
    return path


@contextmanager
def journal(*, writing=False):
    try:
        path = _journal_path()
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
            raise JournalError("The privacy journal must be a private regular file.")
        mode = "rw" if writing else "ro"
        with closing(sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True)) as db:
            if writing:
                db.execute("PRAGMA synchronous=FULL")
                db.execute("PRAGMA secure_delete=ON")
            yield db
    except (OSError, sqlite3.Error) as error:
        raise JournalError("The privacy journal is unavailable.") from error


def initialize():
    try:
        path = _journal_path()
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        with journal(writing=True) as db, db:
            db.execute("BEGIN")
            db.execute("CREATE TABLE metadata (id TEXT NOT NULL, correction_key TEXT)")
            db.execute(OPERATIONS_SCHEMA)
            db.execute(OPERATIONS_INDEX)
            _add_task_identity(db)
            db.execute("INSERT INTO metadata (id) VALUES (?)", (uuid4().hex,))
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError as error:
        raise JournalError(
            "Cannot initialize the privacy journal. An existing file is preserved."
        ) from error


def _add_task_identity(db):
    # Existing visits have no recorded store. Preserve their original ciphertext identity.
    db.execute(
        "ALTER TABLE privacy_operations ADD COLUMN kind TEXT NOT NULL DEFAULT 'visit' "
        "CHECK (kind IN ('visit', 'task'))"
    )
    db.execute(
        "ALTER TABLE privacy_operations ADD COLUMN location INTEGER "
        "CHECK ((kind = 'visit' AND location IS NULL) OR "
        "(kind = 'task' AND typeof(location) = 'integer' AND location > 0))"
    )
    db.execute(
        "ALTER TABLE privacy_operations ADD COLUMN expired INTEGER NOT NULL DEFAULT 0 "
        "CHECK (expired = 0 OR (expired = 1 AND kind = 'task' AND action = 'erase'))"
    )
    db.execute("PRAGMA user_version=2")


def upgrade(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 2:
            return
        if version == 0:
            db.execute("ALTER TABLE metadata ADD COLUMN correction_key TEXT")
            db.execute(OPERATIONS_SCHEMA)
            db.execute(OPERATIONS_INDEX)
            db.execute(
                "INSERT INTO privacy_operations (revision, organization, entry, arrived_at, action) "
                "SELECT revision, organization, entry, arrived_at, action FROM operations"
            )
            db.execute("DROP TABLE operations")
        elif version != 1:
            raise JournalError("The privacy journal schema is unsupported.")
        _add_task_identity(db)


def _cipher(db, *, bind=False):
    key = settings.VISIT_PRIVACY_CORRECTION_KEY
    try:
        cipher = Fernet(key)
    except ValueError, TypeError:
        raise JournalError(
            "Configure the privacy correction key before using rectification."
        ) from None
    fingerprint = sha256(key.encode("ascii")).hexdigest()
    if bind:
        db.execute(
            "UPDATE metadata SET correction_key = ? WHERE correction_key IS NULL", (fingerprint,)
        )
    if db.execute("SELECT correction_key FROM metadata").fetchone() != (fingerprint,):
        raise JournalError("The privacy correction key does not match the journal.")
    return cipher


def decrypt_patch(db, identity, payload):
    try:
        reference, fields = json.loads(_cipher(db).decrypt(payload))
    except InvalidToken, ValueError, TypeError:
        raise JournalError("The journal correction could not be verified.") from None
    if reference != list(identity) or not isinstance(fields, dict):
        raise JournalError("The journal correction is for a different record.")
    return fields


def head(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        query = "SELECT id, (SELECT COALESCE(MAX(revision), 0) FROM operations) FROM metadata"
    elif version in (1, 2):
        query = (
            "SELECT id, (SELECT COALESCE(MAX(revision), 0) FROM privacy_operations) FROM metadata"
        )
    else:
        raise JournalError("The privacy journal schema is unsupported.")
    result = db.execute(query).fetchall()
    if len(result) != 1:
        raise JournalError("Cannot identify the privacy journal.")
    return result[0]


def matched(checkpoint, state):
    return checkpoint is not None and (checkpoint.journal_id, checkpoint.revision) == state


def meets_protected_config(identity, revision):
    configured_revision = settings.VISIT_PRIVACY_MIN_REVISION
    return (
        re.fullmatch(r"[a-f0-9]{32}", settings.VISIT_PRIVACY_JOURNAL_ID) is not None
        and settings.VISIT_PRIVACY_JOURNAL_ID == identity
        and re.fullmatch(r"[0-9]{1,19}", configured_revision) is not None
        and revision >= int(configured_revision)
    )


def current():
    if not settings.VISIT_PRIVACY_JOURNAL:
        return (
            settings.RECOVERY_PROFILE == "synthetic"
            and not VisitPrivacyCheckpoint.objects.filter(pk=1).exists()
        )
    try:
        for _ in range(2):
            checkpoint = VisitPrivacyCheckpoint.objects.filter(pk=1).first()
            with journal() as db:
                state = head(db)
            if settings.RECOVERY_PROFILE != "synthetic" and not meets_protected_config(*state):
                return False
            if matched(checkpoint, state):
                return True
            if (
                checkpoint is None
                or checkpoint.journal_id != state[0]
                or checkpoint.revision >= state[1]
            ):
                return False
            # A privacy update may commit PostgreSQL just after the journal advances.
    except JournalError:
        return False
    return False


def append(db, organization_id, entries, action, *, fields=None):
    references = [(organization_id, entry.pk, entry.arrived_at.isoformat()) for entry in entries]
    return _append(db, references, action, fields, kind="visit", location=None)


def append_tasks(db, organization_id, tasks, action, *, fields=None, expired=False):
    locations = {task.location_id for task in tasks}
    if len(locations) != 1 or any(
        task.location.organization_id != organization_id for task in tasks
    ):
        raise JournalError("Tasks must belong to a single store in the organization.")
    location = locations.pop()
    references = [(organization_id, task.pk, task.created_at.isoformat()) for task in tasks]
    return _append(db, references, action, fields, kind="task", location=location, expired=expired)


def _append(db, references, action, fields, *, kind, location, expired=False):
    with db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version != 2:
            raise JournalError("Upgrade the privacy journal before writing.")
        payload = None
        if fields is not None:
            (reference,) = references
            if kind == "task":
                reference = (kind, location, *reference)
            value = json.dumps([reference, fields], separators=(",", ":")).encode()
            payload = _cipher(db, bind=True).encrypt(value)
        db.executemany(
            "INSERT INTO privacy_operations (organization, entry, arrived_at, action, payload, kind, location, expired) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(*reference, action, payload, kind, location, expired) for reference in references],
        )
        if action == "erase":
            db.executemany(
                "UPDATE privacy_operations SET payload = NULL "
                "WHERE organization = ? AND entry = ? AND arrived_at = ? AND action = 'rectify' "
                "AND kind = ? AND location IS ?",
                [(*reference, kind, location) for reference in references],
            )
    return head(db)[1]
