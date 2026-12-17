"""Camp timetable, timed reminders (Singapore time) and OC venue bookings."""

import sqlite3
from datetime import datetime, timedelta

from .roles import Denied, require, subclans
from .storage import SGT, now, stamp, transaction

TIME_FORMAT = "%Y-%m-%d %H:%M"


def parse_local(text: str) -> datetime:
    """'2024-08-12 09:30' read as Singapore time."""
    return datetime.strptime(text.strip(), TIME_FORMAT).replace(tzinfo=SGT)


def days(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT day FROM timetable GROUP BY day ORDER BY MIN(starts_at)")]


def for_subclan(conn: sqlite3.Connection, actor, day: str, subclan: str) -> list[sqlite3.Row]:
    require(actor, "schedule")
    subclan = subclan.strip().upper()
    if subclan not in subclans(conn):
        raise Denied("❌ Subclan not found. Please enter a valid subclan.")
    return conn.execute(
        "SELECT * FROM timetable WHERE day = ? AND subclan IN (?, '') ORDER BY starts_at",
        (day, subclan),
    ).fetchall()


def queue_due_reminders(conn: sqlite3.Connection, lead_minutes: int, moment: datetime | None = None) -> int:
    """Queue reminders for timetable items starting within `lead_minutes`.

    Marking the reminder as sent and queueing its messages happen in one
    transaction, so after a crash or restart each reminder is queued exactly
    once. Items that already started are skipped (a late reminder is noise).
    Returns the number of messages queued.
    """
    moment = moment or now()
    queued = 0
    for item in conn.execute("SELECT * FROM timetable ORDER BY starts_at").fetchall():
        starts = parse_local(item["starts_at"])
        if not (starts - timedelta(minutes=lead_minutes) <= moment < starts):
            continue
        key = f"{item['starts_at']}|{item['subclan']}|{item['title']}"
        with transaction(conn):
            if conn.execute("SELECT 1 FROM reminders_sent WHERE reminder_key = ?", (key,)).fetchone():
                continue
            conn.execute("INSERT INTO reminders_sent VALUES (?, ?)", (key, stamp(moment)))
            where = "telegram_id IS NOT NULL" + (" AND subclan = ?" if item["subclan"] else "")
            args = (item["subclan"],) if item["subclan"] else ()
            place = f" at {item['location']}" if item["location"] else ""
            text = f"⏰ Reminder: {item['title']}{place} starts at {starts:%I:%M %p} (SGT)."
            cur = conn.execute(
                f"INSERT INTO outbox (telegram_id, text, created_at) "
                f"SELECT telegram_id, ?, ? FROM people WHERE {where}",
                (text, stamp(moment), *args),
            )
            queued += cur.rowcount
    return queued


# --- OC venue bookings -------------------------------------------------------

def booking_months(conn: sqlite3.Connection, actor) -> list[str]:
    require(actor, "bookings")
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT substr(date, 1, 7) FROM bookings WHERE lower(status) = 'confirmed' ORDER BY 1")]


def booking_dates(conn: sqlite3.Connection, actor, month: str) -> list[str]:
    require(actor, "bookings")
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT date FROM bookings WHERE lower(status) = 'confirmed' AND date LIKE ? ORDER BY 1",
        (month + "-%",))]


def booking_types(conn: sqlite3.Connection, actor, date: str) -> list[str]:
    require(actor, "bookings")
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT facility_type FROM bookings WHERE lower(status) = 'confirmed' AND date = ? ORDER BY 1",
        (date,))]


def bookings_on(conn: sqlite3.Connection, actor, date: str, facility_type: str) -> list[sqlite3.Row]:
    require(actor, "bookings")
    return conn.execute(
        "SELECT * FROM bookings WHERE lower(status) = 'confirmed' AND date = ? AND facility_type = ? "
        "ORDER BY start_time, facility",
        (date, facility_type),
    ).fetchall()
