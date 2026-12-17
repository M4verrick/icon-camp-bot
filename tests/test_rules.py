"""Rules: registration, attendance, points, schedule, roles and permissions."""

from datetime import datetime

import pytest

from iconbot import attendance, outbox, points, roles, schedule, tables
from iconbot.roles import PERMISSIONS, Denied
from iconbot.storage import SGT
from tests.conftest import TG, person

CLANS = {"D": "DURIO", "O": "ORCHIDIUM", "M": "MERLIOSA", "Q": "QUILAPIUS"}


# --- roles and permissions -------------------------------------------------------

# The role matrix the original bot's menus gave, plus the new scoring/broadcast rights.
EXPECTED = {
    "register": {"OC", "Game Master"},
    "attendance": {"Facilitator", "Clan Head", "OC", "Game Master"},
    "strength": {"OC", "Game Master"},
    "bookings": {"OC"},
    "booklet": {"Facilitator", "Freshmen"},
    "score": {"Game Master", "OC"},
    "broadcast": {"OC"},
}


def test_permission_table_matches_expected_roles():
    for permission, allowed in EXPECTED.items():
        assert PERMISSIONS[permission] == allowed


# Every organiser rule refuses a freshman, even if they skip the menus.
@pytest.mark.parametrize("call", [
    lambda c, p: attendance.register(c, p, "02000002"),
    lambda c, p: attendance.late_sign_in(c, p, "02000002"),
    lambda c, p: attendance.early_check_out(c, p, "02000002, 5pm, Tuition"),
    lambda c, p: attendance.strength(c, p, CLANS),
    lambda c, p: points.add(c, p, "D1 +5 bribe", "points"),
    lambda c, p: points.view(c, p, "D1", "points"),
    lambda c, p: points.history(c, p, "D1"),
    lambda c, p: schedule.for_subclan(c, p, "Day 1", "D1"),
    lambda c, p: schedule.booking_months(c, p),
    lambda c, p: outbox.queue_broadcast(c, p, "hello all"),
])
def test_freshman_is_refused_every_organiser_action(conn, call):
    with pytest.raises(Denied):
        call(conn, person(conn, "fresh"))


def test_facilitator_cannot_register_or_score(conn):
    faci = person(conn, "faci")
    with pytest.raises(Denied):
        attendance.register(conn, faci, "02000001")
    with pytest.raises(Denied):
        points.add(conn, faci, "D1 +100 self-award", "points")


def test_logged_out_user_has_no_rights(conn):
    assert not roles.can(None, "attendance")


def test_login_links_by_username_and_survives_reconnect(conn):
    conn.execute("UPDATE people SET telegram_id = NULL")
    p = roles.login(conn, 555, "@FRESH_Fiona")  # case and '@' do not matter
    assert p["student_id"] == "02000001"
    assert roles.by_telegram_id(conn, 555)["name"] == "Fiona Ng"


def test_login_refuses_unknown_missing_and_taken_usernames(conn):
    with pytest.raises(Denied):
        roles.login(conn, 556, "stranger")
    with pytest.raises(Denied):
        roles.login(conn, 556, None)
    with pytest.raises(Denied):  # fresh_fiona is already linked to TG['fresh']
        roles.login(conn, 556, "fresh_fiona")


def test_logout_unlinks(conn):
    roles.logout(conn, TG["fresh"])
    assert roles.by_telegram_id(conn, TG["fresh"]) is None


# --- registration and attendance ----------------------------------------------------

def test_registration_and_duplicates(conn):
    oc = person(conn, "oc")
    added, dupes = attendance.register(conn, oc, "02000001 02000002")
    assert [sid for sid, _ in added] == ["02000001", "02000002"] and dupes == []
    added, dupes = attendance.register(conn, oc, "02000002, 02000003 02000003")
    assert [sid for sid, _ in added] == ["02000003"] and dupes == ["02000002"]
    assert conn.execute("SELECT COUNT(*) FROM registrations").fetchone()[0] == 3


@pytest.mark.parametrize("text", ["", "1234567", "12345678", "0123456a", "0" * 9, "01000001 abc"])
def test_registration_rejects_malformed_ids(conn, text):
    with pytest.raises(Denied):
        attendance.register(conn, person(conn, "oc"), text)


def test_registration_rejects_whole_message_if_any_id_unknown(conn):
    with pytest.raises(Denied, match="09999999"):
        attendance.register(conn, person(conn, "oc"), "02000001 09999999")
    assert conn.execute("SELECT COUNT(*) FROM registrations").fetchone()[0] == 0


def test_too_many_ids_rejected(conn):
    with pytest.raises(Denied):
        attendance.register(conn, person(conn, "oc"), " ".join(f"0{i:07d}" for i in range(101)))


def test_late_sign_in_registers_and_early_check_out_changes_strength(conn):
    faci = person(conn, "faci")
    attendance.late_sign_in(conn, faci, "02000001 02000002")
    sid, name = attendance.early_check_out(conn, faci, "02000002, 13/8 9:00 AM, Family dinner, then home")
    assert (sid, name) == ("02000002", "Felix Goh")
    reason = conn.execute("SELECT reason FROM attendance WHERE kind = 'early_check_out'").fetchone()[0]
    assert reason == "Family dinner, then home"  # commas allowed in the reason

    groups = attendance.strength(conn, person(conn, "oc"), CLANS)
    assert ("D1", 1, 3) in groups["DURIO"]  # faci + 2 freshmen; one checked out
    attendance.late_sign_in(conn, faci, "02000002")  # back again
    groups = attendance.strength(conn, person(conn, "oc"), CLANS)
    assert ("D1", 2, 3) in groups["DURIO"]
    assert {g[0] for g in groups["STAFF"]} == {"OC", "GM", "CH"}


@pytest.mark.parametrize("text", ["02000001", "02000001, 5pm", "02000001, , Tuition", "123, 5pm, x",
                                  "02000001, " + "x" * 60 + ", reason"])
def test_early_check_out_bad_input(conn, text):
    with pytest.raises(Denied):
        attendance.early_check_out(conn, person(conn, "faci"), text)


# --- points ----------------------------------------------------------------------

def test_points_add_total_history_and_undo(conn):
    gm, gm2, oc = person(conn, "gm"), person(conn, "gm2"), person(conn, "oc")
    entry, sub, delta, total = points.add(conn, gm, "d1 +50 Won station 3", "points")
    assert (sub, delta, total) == ("D1", 50, 50)
    points.add(conn, gm2, "D1 -10 Late to station", "points")
    points.add(conn, gm, "D1 20 Auction", "credits")
    assert points.total(conn, "D1", "points") == 40
    assert points.total(conn, "D1", "credits") == 20

    with pytest.raises(Denied):  # another game master cannot undo gm's entry
        points.undo(conn, gm2, entry)
    assert points.undo(conn, gm, entry) == ("D1", "points", -10)
    with pytest.raises(Denied):  # and nobody can undo it twice
        points.undo(conn, oc, entry)

    _, _, _, total = points.add(conn, gm2, "D1 +5 bonus", "points")
    second = conn.execute("SELECT MAX(id) FROM points").fetchone()[0]
    assert points.undo(conn, oc, second)[2] == total - 5  # an OC can undo anyone's entry

    hist = points.history(conn, oc, "D1")
    assert hist[0]["reason"] == f"undo #{second}"
    assert any(r["undone_by"] for r in hist)
    assert {r["scorer_name"] for r in hist} >= {"Gary Tan", "Grace Lim", "Olivia Chen"}


@pytest.mark.parametrize("text", ["", "D1", "D1 +50", "D1 lots won", "ZZ9 +5 nope", "D1 0 nothing",
                                  "D1 +99999 too much", "D1 +5 " + "x" * 201])
def test_points_bad_input(conn, text):
    with pytest.raises(Denied):
        points.add(conn, person(conn, "gm"), text, "points")


def test_same_message_redelivered_is_counted_once(conn):
    gm = person(conn, "gm")
    first = points.add(conn, gm, "D1 +30 relay", "points", source="102:77")
    again = points.add(conn, gm, "D1 +30 relay", "points", source="102:77")
    assert first[0] == again[0] and points.total(conn, "D1", "points") == 30


def test_undo_of_an_undo_and_missing_entry_refused(conn):
    gm = person(conn, "gm")
    entry = points.add(conn, gm, "D1 +5 x", "points")[0]
    points.undo(conn, gm, entry)
    undo_row = conn.execute("SELECT id FROM points WHERE undoes = ?", (entry,)).fetchone()[0]
    with pytest.raises(Denied):
        points.undo(conn, gm, undo_row)
    with pytest.raises(Denied):
        points.undo(conn, gm, 12345)


# --- schedule and reminders -----------------------------------------------------------

TIMETABLE = [
    ["day", "starts_at", "subclan", "title", "location"],
    ["Day 1", "2024-08-12 09:00", "", "Opening ceremony", "SMU Hall"],
    ["Day 1", "2024-08-12 10:00", "D1", "Station games", "Level 2"],
    ["Day 1", "2024-08-12 10:30", "O1", "Station games", "Level 3"],
    ["Day 3", "2024-08-14 09:00", "", "Sentosa trip", "Fort Siloso"],
]


def test_schedule_for_subclan_includes_everyone_items(conn):
    tables.import_tables(conn, {"timetable": TIMETABLE})
    assert schedule.days(conn) == ["Day 1", "Day 3"]
    rows = schedule.for_subclan(conn, person(conn, "ch"), "Day 1", "d1")
    assert [r["title"] for r in rows] == ["Opening ceremony", "Station games"]
    with pytest.raises(Denied):
        schedule.for_subclan(conn, person(conn, "ch"), "Day 1", "XX")


def test_reminders_in_singapore_time_once_each(conn):
    tables.import_tables(conn, {"timetable": TIMETABLE})
    sgt = lambda h, m: datetime(2024, 8, 12, h, m, tzinfo=SGT)  # noqa: E731
    assert schedule.queue_due_reminders(conn, 15, sgt(8, 40)) == 0  # too early
    assert schedule.queue_due_reminders(conn, 15, sgt(8, 45)) == len(TG)  # everyone, 15 min before
    assert schedule.queue_due_reminders(conn, 15, sgt(8, 50)) == 0  # not twice
    # 09:50 SGT is 01:50 UTC: the same instant expressed in UTC must give the same result.
    from datetime import timezone
    utc = sgt(9, 50).astimezone(timezone.utc)
    assert schedule.queue_due_reminders(conn, 15, utc) == 3  # D1 only: faci + 2 freshmen
    assert schedule.queue_due_reminders(conn, 15, sgt(10, 20)) == 1  # O1: one freshman
    # The bot was down during the Day 3 reminder window: once the item has started it is skipped.
    assert schedule.queue_due_reminders(conn, 15, datetime(2024, 8, 14, 9, 1, tzinfo=SGT)) == 0
    texts = [r[0] for r in conn.execute("SELECT text FROM outbox")]
    assert "starts at 09:00 AM (SGT)" in texts[0]


def test_bookings_only_confirmed_and_oc_only(conn):
    tables.import_tables(conn, {"bookings": [
        ["reference", "facility", "facility_type", "date", "start_time", "end_time", "status"],
        ["R1", "SR 2-1", "Seminar Room", "2024-08-12", "09:00", "12:00", "Confirmed"],
        ["R2", "SR 2-2", "Seminar Room", "2024-08-12", "13:00", "15:00", "Cancelled"],
        ["R3", "Hall", "Hall", "2024-09-01", "09:00", "18:00", "confirmed"],
    ]})
    oc = person(conn, "oc")
    assert schedule.booking_months(conn, oc) == ["2024-08", "2024-09"]
    assert [r["reference"] for r in schedule.bookings_on(conn, oc, "2024-08-12", "Seminar Room")] == ["R1"]
    with pytest.raises(Denied):
        schedule.booking_months(conn, person(conn, "gm"))
