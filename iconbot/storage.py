"""SQLite storage: the single source of truth for the bot.

Every table lives here so the whole data model can be read in one place.
"""

import os
import sqlite3
from datetime import datetime, timedelta, timezone

# Singapore has used UTC+8 all year since 1982, so a fixed offset is exact
# and needs no tzdata package in the container.
SGT = timezone(timedelta(hours=8), "SGT")

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    student_id        TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    telegram_username TEXT NOT NULL,          -- lower case, no '@'
    role              TEXT NOT NULL,
    subclan           TEXT NOT NULL,
    telegram_id       INTEGER UNIQUE          -- set when the person logs in
);
CREATE INDEX IF NOT EXISTS people_username ON people(telegram_username);

CREATE TABLE IF NOT EXISTS registrations (
    student_id    TEXT PRIMARY KEY REFERENCES people(student_id),
    registered_at TEXT NOT NULL,
    registered_by TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attendance (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id      TEXT NOT NULL REFERENCES people(student_id),
    kind            TEXT NOT NULL CHECK (kind IN ('late_sign_in', 'early_check_out')),
    at              TEXT NOT NULL,
    expected_return TEXT NOT NULL DEFAULT '',
    reason          TEXT NOT NULL DEFAULT '',
    recorded_by     TEXT NOT NULL
);

-- Append-only points ledger. Totals are SUM(delta); an undo is a new row
-- that reverses an earlier one, so nothing is ever overwritten.
CREATE TABLE IF NOT EXISTS points (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    subclan  TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('points', 'credits')),
    delta    INTEGER NOT NULL,
    reason   TEXT NOT NULL,
    scorer   TEXT NOT NULL,                   -- student_id of the scorer
    at       TEXT NOT NULL,
    undoes   INTEGER UNIQUE REFERENCES points(id),  -- one undo per entry
    source   TEXT UNIQUE                      -- chat:message, stops double counting a re-delivered message
);

CREATE TABLE IF NOT EXISTS timetable (
    day      TEXT NOT NULL,
    starts_at TEXT NOT NULL,                  -- 'YYYY-MM-DD HH:MM' Singapore time
    subclan  TEXT NOT NULL DEFAULT '',        -- '' means everyone
    title    TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (starts_at, subclan, title)
);

CREATE TABLE IF NOT EXISTS reminders_sent (
    reminder_key TEXT PRIMARY KEY,
    sent_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bookings (
    reference     TEXT PRIMARY KEY,
    facility      TEXT NOT NULL,
    facility_type TEXT NOT NULL,
    date          TEXT NOT NULL,              -- 'YYYY-MM-DD'
    start_time    TEXT NOT NULL,
    end_time      TEXT NOT NULL,
    status        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    name     TEXT NOT NULL,
    position TEXT NOT NULL,
    telegram TEXT NOT NULL,
    PRIMARY KEY (position, name)
);

-- What each chat is waiting to type next (e.g. a list of IDs).
CREATE TABLE IF NOT EXISTS chat_state (
    telegram_id INTEGER PRIMARY KEY,
    action      TEXT NOT NULL,
    payload     TEXT NOT NULL DEFAULT ''
);

-- Durable queue of outgoing broadcast/reminder messages. Survives restarts.
CREATE TABLE IF NOT EXISTS outbox (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL,
    text        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'sent', 'blocked', 'failed')),
    attempts    INTEGER NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox(status, id);
"""


def now() -> datetime:
    return datetime.now(SGT)


def stamp(moment: datetime | None = None) -> str:
    return (moment or now()).isoformat(timespec="seconds")


def connect(path: str) -> sqlite3.Connection:
    """Open the database, creating the schema if needed."""
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    # isolation_level=None: we open transactions ourselves with BEGIN IMMEDIATE,
    # which takes the write lock up front so two writers queue instead of racing.
    conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn


class transaction:
    """`with transaction(conn):` runs the block in one write transaction."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        self.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False


def backup(db_path: str, dest_path: str) -> None:
    """Copy a live database safely (SQLite online backup), then verify the copy."""
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)  # never creates an empty source
    dst = sqlite3.connect(dest_path)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    check_file(dest_path)


def check_file(path: str) -> None:
    """Raise ValueError unless `path` is an intact iconbot database."""
    if not os.path.isfile(path):
        raise ValueError(f"{path} does not exist")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError(f"{path} failed the integrity check")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"{path} is not a SQLite database: {exc}") from exc
    finally:
        conn.close()
    missing = {"people", "points", "registrations", "attendance"} - tables
    if missing:
        raise ValueError(f"{path} is not an iconbot database (missing {sorted(missing)})")


def restore(backup_path: str, db_path: str) -> None:
    """Replace the database with a verified backup. Stop the bot first."""
    check_file(backup_path)
    tmp = db_path + ".restoring"
    backup(backup_path, tmp)  # copy through SQLite so the result is self-contained
    for suffix in ("-wal", "-shm"):
        if os.path.exists(db_path + suffix):
            os.remove(db_path + suffix)
    os.replace(tmp, db_path)
