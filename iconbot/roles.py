"""Who people are, how they log in, and what each role may do."""

import re
import sqlite3

from .storage import transaction

ROLES = ("Freshmen", "Facilitator", "Clan Head", "Game Master", "OC")

# Every organiser action is listed here. Menus are built from this table and
# every rule function checks it again, so a hidden button is never the only guard.
PERMISSIONS = {
    "register": {"OC", "Game Master"},
    "attendance": {"Facilitator", "Clan Head", "OC", "Game Master"},
    "strength": {"OC", "Game Master"},
    "bookings": {"OC"},
    "points_view": {"Facilitator", "Clan Head", "OC", "Game Master"},
    "score": {"Game Master", "OC"},
    "undo_any": {"OC"},
    "schedule": {"Facilitator", "Clan Head", "OC", "Game Master"},
    "booklet": {"Facilitator", "Freshmen"},
    "broadcast": {"OC"},
}

STUDENT_ID = re.compile(r"0\d{7}")
USERNAME = re.compile(r"[a-z0-9_]{4,32}")


class Denied(Exception):
    """The person is not allowed to do this. The message is shown to them."""


def can(person, permission: str) -> bool:
    return person is not None and person["role"] in PERMISSIONS[permission]


def require(person, permission: str) -> None:
    if not can(person, permission):
        raise Denied("❌ You do not have permission to do that.")


def clean_username(raw: str) -> str:
    return raw.strip().lstrip("@").lower()


def by_telegram_id(conn: sqlite3.Connection, telegram_id: int):
    return conn.execute("SELECT * FROM people WHERE telegram_id = ?", (telegram_id,)).fetchone()


def login(conn: sqlite3.Connection, telegram_id: int, username: str | None):
    """Link a Telegram account to its masterlist row by Telegram username.

    The link is stored, so a restart does not log anyone out. Once linked,
    the numeric Telegram id is what identifies the person, not the username.
    """
    if not username:
        raise Denied("❌ Please set a Telegram username to use this bot.")
    with transaction(conn):
        person = conn.execute(
            "SELECT * FROM people WHERE telegram_username = ?", (clean_username(username),)
        ).fetchone()
        if person is None:
            raise Denied("❌ Access denied. Your Telegram username is not on the camp masterlist.")
        if person["telegram_id"] not in (None, telegram_id):
            raise Denied("❌ This masterlist entry is already linked to another Telegram account. Please contact an OC.")
        conn.execute("UPDATE people SET telegram_id = NULL WHERE telegram_id = ?", (telegram_id,))
        conn.execute("UPDATE people SET telegram_id = ? WHERE student_id = ?", (telegram_id, person["student_id"]))
    return by_telegram_id(conn, telegram_id)


def logout(conn: sqlite3.Connection, telegram_id: int) -> None:
    with transaction(conn):
        conn.execute("UPDATE people SET telegram_id = NULL WHERE telegram_id = ?", (telegram_id,))
        conn.execute("DELETE FROM chat_state WHERE telegram_id = ?", (telegram_id,))


def subclans(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT DISTINCT subclan FROM people")}


def name_of(conn: sqlite3.Connection, student_id: str) -> str:
    row = conn.execute("SELECT name FROM people WHERE student_id = ?", (student_id,)).fetchone()
    return row["name"] if row else student_id


def contact_positions(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT position FROM contacts ORDER BY position")]


def contacts_for(conn: sqlite3.Connection, position: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM contacts WHERE position = ? ORDER BY name", (position,)).fetchall()


# --- chat state: what a chat is expected to type next -----------------------

def set_state(conn: sqlite3.Connection, telegram_id: int, action: str, payload: str = "") -> None:
    conn.execute(
        "INSERT INTO chat_state VALUES (?, ?, ?) ON CONFLICT(telegram_id) DO UPDATE "
        "SET action = excluded.action, payload = excluded.payload",
        (telegram_id, action, payload),
    )


def get_state(conn: sqlite3.Connection, telegram_id: int):
    return conn.execute("SELECT action, payload FROM chat_state WHERE telegram_id = ?", (telegram_id,)).fetchone()


def clear_state(conn: sqlite3.Connection, telegram_id: int) -> None:
    conn.execute("DELETE FROM chat_state WHERE telegram_id = ?", (telegram_id,))
