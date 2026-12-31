"""Exercise the journal upgrade with synthetic, private SQLite data."""

import sqlite3
from contextlib import closing

import pytest

from shift_manager.queue import privacy_journal


@pytest.fixture
def v1_journal(tmp_path):
    path = tmp_path / "journal.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        path.chmod(0o600)
        with db:
            db.execute("CREATE TABLE metadata (id TEXT NOT NULL, correction_key TEXT)")
            db.execute(
                """CREATE TABLE privacy_operations (
                    revision INTEGER PRIMARY KEY,
                    organization INTEGER NOT NULL,
                    entry INTEGER NOT NULL,
                    arrived_at TEXT NOT NULL,
                    action TEXT NOT NULL CHECK (
                        action IN ('restrict', 'block', 'erase', 'rectify', 'release')
                    ),
                    payload BLOB
                )"""
            )
            db.execute(
                "CREATE INDEX privacy_operations_visit ON privacy_operations "
                "(organization, entry, arrived_at, action, revision)"
            )
            db.execute("PRAGMA user_version=1")
            db.execute("INSERT INTO metadata VALUES (?, ?)", ("synthetic-journal", "a" * 64))
            db.execute(
                "INSERT INTO privacy_operations VALUES (?, ?, ?, ?, ?, ?)",
                (7, 11, 12, "2026-01-02T03:04:05+00:00", "rectify", b"opaque-ciphertext"),
            )
        yield db


def test_upgrade_preserves_v1_identity_revision_and_opaque_correction(v1_journal):
    db = v1_journal
    original_head = privacy_journal.head(db)
    original_metadata = db.execute("SELECT * FROM metadata").fetchall()
    original_row = db.execute("SELECT * FROM privacy_operations").fetchone()

    privacy_journal.upgrade(db)

    assert db.execute("PRAGMA user_version").fetchone() == (2,)
    assert privacy_journal.head(db) == original_head == ("synthetic-journal", 7)
    assert db.execute("SELECT * FROM metadata").fetchall() == original_metadata
    assert db.execute(
        "SELECT revision, organization, entry, arrived_at, action, payload, kind, location "
        "FROM privacy_operations"
    ).fetchone() == (*original_row, "visit", None)

    privacy_journal.upgrade(db)
    assert privacy_journal.head(db) == original_head
    assert db.execute(
        "SELECT revision, organization, entry, arrived_at, action, payload, kind, location "
        "FROM privacy_operations"
    ).fetchall() == [(*original_row, "visit", None)]
    assert db.execute("SELECT * FROM metadata").fetchall() == original_metadata


def test_task_without_location_is_rejected(v1_journal):
    db = v1_journal
    privacy_journal.upgrade(db)
    with pytest.raises(sqlite3.IntegrityError), db:
        db.execute(
            "INSERT INTO privacy_operations "
            "(organization, entry, arrived_at, action, kind, location) VALUES (?, ?, ?, ?, ?, ?)",
            (11, 13, "2026-01-02T03:04:05+00:00", "erase", "task", None),
        )
    assert privacy_journal.head(db) == ("synthetic-journal", 7)


def test_unknown_version_is_denied_without_changes(v1_journal):
    db = v1_journal
    db.execute("PRAGMA user_version=99")
    before = db.execute("SELECT * FROM privacy_operations").fetchall()
    with pytest.raises(privacy_journal.JournalError):
        privacy_journal.upgrade(db)
    with pytest.raises(privacy_journal.JournalError):
        privacy_journal.head(db)
    assert db.execute("PRAGMA user_version").fetchone() == (99,)
    assert db.execute("SELECT * FROM privacy_operations").fetchall() == before
