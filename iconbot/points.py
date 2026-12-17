"""Subclan points and Day 3 credits, kept as an append-only ledger."""

import re
import sqlite3

from .roles import Denied, can, require, subclans
from .storage import stamp, transaction

CURRENCIES = {"points": "points", "credits": "Day 3 credits"}
MAX_DELTA = 10_000
SCORE_FORMAT = re.compile(r"(?P<subclan>\S+)\s+(?P<delta>[+-]?\d{1,6})(?:\s+(?P<reason>.+))?", re.S)


def total(conn: sqlite3.Connection, subclan: str, currency: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(delta), 0) FROM points WHERE subclan = ? AND currency = ?", (subclan, currency)
    ).fetchone()
    return row[0]


def view(conn: sqlite3.Connection, actor, subclan: str, currency: str) -> int:
    require(actor, "points_view")
    subclan = subclan.strip().upper()
    if subclan not in subclans(conn):
        raise Denied(f"❌ Subclan '{subclan}' not found. Please key in a proper subclan again.")
    return total(conn, subclan, currency)


def add(conn: sqlite3.Connection, actor, text: str, currency: str, source: str | None = None):
    """Parse 'SUBCLAN AMOUNT reason' and add one ledger row.

    Returns (entry id, subclan, delta, new total). `source` identifies the
    Telegram message; a re-delivered message is recognised and not counted twice.
    Two scorers adding at the same time both count: each add is a separate
    row inserted inside its own write transaction, so neither overwrites the other.
    """
    require(actor, "score")
    if currency not in CURRENCIES:
        raise Denied("❌ Unknown currency.")
    match = SCORE_FORMAT.fullmatch(text.strip())
    if not match:
        raise Denied("❌ Please send: <b>SUBCLAN AMOUNT reason</b>\nExample: D1 +50 Won station 3")
    subclan = match["subclan"].upper()
    delta = int(match["delta"])
    reason = (match["reason"] or "").strip()
    if not reason:
        raise Denied("❌ Please add a reason after the amount, e.g. D1 +50 Won station 3")
    if delta == 0 or abs(delta) > MAX_DELTA:
        raise Denied(f"❌ The amount must be between -{MAX_DELTA} and {MAX_DELTA}, and not 0.")
    if len(reason) > 200:
        raise Denied("❌ Please keep the reason under 200 characters.")
    with transaction(conn):
        if subclan not in subclans(conn):
            raise Denied(f"❌ Subclan '{subclan}' not found.")
        if source:
            seen = conn.execute("SELECT id, subclan, delta FROM points WHERE source = ?", (source,)).fetchone()
            if seen:
                return seen["id"], seen["subclan"], seen["delta"], total(conn, seen["subclan"], currency)
        cur = conn.execute(
            "INSERT INTO points (subclan, currency, delta, reason, scorer, at, source) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (subclan, currency, delta, reason, actor["student_id"], stamp(), source),
        )
        return cur.lastrowid, subclan, delta, total(conn, subclan, currency)


def undo(conn: sqlite3.Connection, actor, entry_id: int):
    """Reverse a ledger entry by adding its opposite. Returns (subclan, currency, new total).

    Only the original scorer or an OC may undo, and each entry can be undone once
    (the UNIQUE constraint on `undoes` enforces that even under a race).
    """
    require(actor, "score")
    with transaction(conn):
        entry = conn.execute("SELECT * FROM points WHERE id = ?", (entry_id,)).fetchone()
        if entry is None:
            raise Denied("❌ That entry does not exist.")
        if entry["undoes"] is not None:
            raise Denied("❌ An undo cannot itself be undone. Add a new score instead.")
        if entry["scorer"] != actor["student_id"] and not can(actor, "undo_any"):
            raise Denied("❌ Only the person who added this score, or an OC, can undo it.")
        if conn.execute("SELECT 1 FROM points WHERE undoes = ?", (entry_id,)).fetchone():
            raise Denied(f"❌ Entry #{entry_id} was already undone.")
        conn.execute(
            "INSERT INTO points (subclan, currency, delta, reason, scorer, at, undoes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (entry["subclan"], entry["currency"], -entry["delta"], f"undo #{entry_id}",
             actor["student_id"], stamp(), entry_id),
        )
        return entry["subclan"], entry["currency"], total(conn, entry["subclan"], entry["currency"])


def history(conn: sqlite3.Connection, actor, subclan: str, limit: int = 15) -> list[sqlite3.Row]:
    """The audit trail: latest ledger rows for a subclan, with who scored them."""
    require(actor, "score")
    subclan = subclan.strip().upper()
    if subclan not in subclans(conn):
        raise Denied(f"❌ Subclan '{subclan}' not found.")
    return conn.execute(
        """SELECT p.*, COALESCE(s.name, p.scorer) AS scorer_name,
                  (SELECT u.id FROM points u WHERE u.undoes = p.id) AS undone_by
           FROM points p LEFT JOIN people s ON s.student_id = p.scorer
           WHERE p.subclan = ? ORDER BY p.id DESC LIMIT ?""",
        (subclan, limit),
    ).fetchall()
