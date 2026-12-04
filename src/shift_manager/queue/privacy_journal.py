"""Durable privacy markers stored outside the application's backup boundary."""

import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from django.conf import settings

from shift_manager.queue.models import VisitPrivacyCheckpoint


class JournalError(Exception):
    pass


def _journal_path():
    path = Path(settings.VISIT_PRIVACY_JOURNAL)
    if not path.is_absolute():
        raise JournalError("Configure an absolute path for the privacy journal.")
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o077:
        raise JournalError("Use a private directory for the privacy journal.")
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
            yield db
    except (OSError, sqlite3.Error) as error:
        raise JournalError("The privacy journal is unavailable.") from error


def initialize():
    try:
        path = _journal_path()
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        with journal(writing=True) as db, db:
            db.executescript("""
                CREATE TABLE metadata (id TEXT NOT NULL);
                CREATE TABLE operations (
                    revision INTEGER PRIMARY KEY,
                    organization INTEGER NOT NULL,
                    entry INTEGER NOT NULL,
                    arrived_at TEXT NOT NULL,
                    action TEXT NOT NULL CHECK (action IN ('restrict', 'block', 'erase'))
                );
                """)
            db.execute("INSERT INTO metadata VALUES (?)", (uuid4().hex,))
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError as error:
        raise JournalError(
            "Cannot initialize the privacy journal. An existing file is preserved."
        ) from error


def head(db):
    result = db.execute(
        "SELECT id, (SELECT COALESCE(MAX(revision), 0) FROM operations) FROM metadata"
    ).fetchall()
    if len(result) != 1:
        raise JournalError("Cannot identify the privacy journal.")
    return result[0]


def matched(checkpoint, state):
    return checkpoint is not None and (checkpoint.journal_id, checkpoint.revision) == state


def current():
    checkpoint = VisitPrivacyCheckpoint.objects.filter(pk=1).first()
    if not settings.VISIT_PRIVACY_JOURNAL:
        return checkpoint is None
    try:
        with journal() as db:
            return matched(checkpoint, head(db))
    except JournalError:
        return False


def append(db, organization_id, entries, action):
    with db:
        db.executemany(
            "INSERT INTO operations (organization, entry, arrived_at, action) VALUES (?, ?, ?, ?)",
            [
                (organization_id, entry.pk, entry.arrived_at.isoformat(), action)
                for entry in entries
            ],
        )
    return head(db)[1]
