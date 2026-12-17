"""Registration, late sign-in, early check-out and camp strength."""

import re
import sqlite3

from .roles import STUDENT_ID, Denied, require
from .storage import stamp, transaction

MAX_IDS_PER_MESSAGE = 100
STAFF_GROUPS = ("OC", "GM", "CH", "MC")


def parse_ids(text: str) -> list[str]:
    """Split a message into student IDs, rejecting anything malformed."""
    ids = [part for part in re.split(r"[\s,]+", text.strip()) if part]
    if not ids:
        raise Denied("❌ Please send at least one ID.")
    if len(ids) > MAX_IDS_PER_MESSAGE:
        raise Denied(f"❌ Please send at most {MAX_IDS_PER_MESSAGE} IDs at a time.")
    bad = [i for i in ids if not STUDENT_ID.fullmatch(i)]
    if bad:
        raise Denied(
            "❌ Please ensure all IDs are 8 digits long, start with 0, and are separated by spaces.\n"
            "Not valid: " + ", ".join(bad[:10])
        )
    return list(dict.fromkeys(ids))  # drop repeats, keep order


def _require_known(conn: sqlite3.Connection, ids: list[str]) -> dict[str, str]:
    marks = ",".join("?" * len(ids))
    names = dict(conn.execute(f"SELECT student_id, name FROM people WHERE student_id IN ({marks})", ids).fetchall())
    unknown = [i for i in ids if i not in names]
    if unknown:
        raise Denied("❌ The following ID(s) are not on the masterlist:\n" + "\n".join(unknown) + "\nPlease re-submit.")
    return names


def register(conn: sqlite3.Connection, actor, text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Register IDs. Returns (newly registered (id, name), already registered ids).

    Unknown or malformed IDs reject the whole message, as in the original bot.
    The primary key on registrations makes a second registration impossible,
    even if two organisers send the same ID at the same moment.
    """
    require(actor, "register")
    ids = parse_ids(text)
    with transaction(conn):
        names = _require_known(conn, ids)
        added, duplicates = [], []
        for sid in ids:
            cur = conn.execute(
                "INSERT INTO registrations VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                (sid, stamp(), actor["student_id"]),
            )
            if cur.rowcount:
                added.append((sid, names[sid]))
            else:
                duplicates.append(sid)
    return added, duplicates


def late_sign_in(conn: sqlite3.Connection, actor, text: str) -> list[tuple[str, str]]:
    """Sign people in late. Anyone not yet registered is registered too."""
    require(actor, "attendance")
    ids = parse_ids(text)
    with transaction(conn):
        names = _require_known(conn, ids)
        for sid in ids:
            conn.execute(
                "INSERT INTO registrations VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                (sid, stamp(), actor["student_id"]),
            )
            conn.execute(
                "INSERT INTO attendance (student_id, kind, at, recorded_by) VALUES (?, 'late_sign_in', ?, ?)",
                (sid, stamp(), actor["student_id"]),
            )
    return [(sid, names[sid]) for sid in ids]


def early_check_out(conn: sqlite3.Connection, actor, text: str) -> tuple[str, str]:
    """Record 'ID, expected return, reason' (the reason may contain commas)."""
    require(actor, "attendance")
    parts = [p.strip() for p in text.split(",", 2)]
    if len(parts) != 3 or not all(parts):
        raise Denied(
            "❌ Please send the details in the correct format:\n"
            "<b>Student ID, Expected Return Date and Time, Reason</b>\n\n"
            "Example: 01234567, 12/8 5:30 PM, Tuition"
        )
    sid, expected_return, reason = parts
    if not STUDENT_ID.fullmatch(sid):
        raise Denied("❌ Please submit a valid ID (8 digits, starting with 0).")
    if len(expected_return) > 50 or len(reason) > 200:
        raise Denied("❌ Please keep the return time under 50 characters and the reason under 200.")
    with transaction(conn):
        names = _require_known(conn, [sid])
        conn.execute(
            "INSERT INTO registrations VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            (sid, stamp(), actor["student_id"]),
        )
        conn.execute(
            "INSERT INTO attendance (student_id, kind, at, expected_return, reason, recorded_by) "
            "VALUES (?, 'early_check_out', ?, ?, ?, ?)",
            (sid, stamp(), expected_return, reason, actor["student_id"]),
        )
    return sid, names[sid]


# Present = registered, and the latest attendance event is not a check-out.
PRESENT_SQL = """
SELECT p.subclan,
       SUM(CASE WHEN r.student_id IS NOT NULL AND COALESCE((
             SELECT a.kind FROM attendance a WHERE a.student_id = p.student_id
             ORDER BY a.id DESC LIMIT 1), '') <> 'early_check_out' THEN 1 ELSE 0 END) AS present,
       COUNT(*) AS total
FROM people p LEFT JOIN registrations r ON r.student_id = p.student_id
GROUP BY p.subclan ORDER BY p.subclan
"""


def strength(conn: sqlite3.Connection, actor, clans: dict[str, str]) -> dict[str, list[tuple[str, int, int]]]:
    """Present/total per subclan, grouped into staff and each clan.

    `clans` maps a subclan's first letter to the clan name, e.g. {"D": "DURIO"}.
    """
    require(actor, "strength")
    groups: dict[str, list[tuple[str, int, int]]] = {"STAFF": []}
    groups.update({clan: [] for clan in clans.values()})
    for row in conn.execute(PRESENT_SQL):
        sub, present, total = row["subclan"], row["present"], row["total"]
        if sub in STAFF_GROUPS:
            groups["STAFF"].append((sub, present, total))
        elif sub[:1] in clans:
            groups[clans[sub[:1]]].append((sub, present, total))
        else:
            groups.setdefault("OTHER", []).append((sub, present, total))
    return groups
