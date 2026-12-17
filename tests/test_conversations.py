"""Whole conversations through the real handlers, with Telegram faked at the HTTP layer."""

import os

from iconbot import points, roles
from tests.conftest import TG, USERNAMES, person
from tests.fake_telegram import button_update, location_update, text_update
from tests.test_rules import TIMETABLE


async def login(h, key):
    await h.send(text_update(TG[key], "/start", USERNAMES[key]))
    await h.send(button_update(TG[key], "login", USERNAMES[key]))
    await h.send(button_update(TG[key], "begin", USERNAMES[key]))


async def test_unknown_user_is_turned_away(harness):
    await harness.send(text_update(500, "/start", "stranger"))
    assert harness.fake.last_buttons(500) == ["login", "clans"]
    await harness.send(button_update(500, "login", "stranger"))
    assert "not on the camp masterlist" in harness.fake.last_text(500)
    await harness.send(button_update(500, "att", "stranger"))
    assert "Access denied" in harness.fake.last_text(500)
    await harness.send(text_update(500, "01000001", "stranger"))
    assert "Access denied" in harness.fake.last_text(500)


async def test_freshman_login_menu_and_hidden_organiser_actions(harness):
    h, uid = harness, TG["fresh"]
    await login(h, "fresh")
    assert "Island Of Chronosia" in h.fake.texts(uid)[-2]
    menu = h.fake.last_buttons(uid)
    assert "booklet" in menu and "att" not in menu and "pts" not in menu and "bcast" not in menu
    # Pressing an organiser button anyway (e.g. an old message) is refused by the rule check.
    for data in ["att", "att:registration", "pts:add:points", "str", "bk", "bcast", "undo:1"]:
        await h.send(button_update(uid, data, USERNAMES["fresh"]))
        assert "permission" in h.fake.last_text(uid), data


async def test_registration_conversation_with_bad_input_and_duplicates(harness):
    h, uid = harness, TG["oc"]
    await login(h, "oc")
    assert {"bk", "str", "att", "pts", "sch", "bcast"} <= set(h.fake.last_buttons(uid))
    await h.send(button_update(uid, "att"))
    await h.send(button_update(uid, "att:registration"))
    await h.send(text_update(uid, "hello there"))
    assert "8 digits" in h.fake.last_text(uid)
    await h.send(text_update(uid, "02000001 02000002"))  # state kept after a mistake, so this works
    assert "02000001 - Fiona Ng" in h.fake.texts(uid)[-2]
    await h.send(button_update(uid, "att:registration"))
    await h.send(text_update(uid, "02000002 02000003"))
    assert "Already registered" in h.fake.texts(uid)[-2]
    assert h.conn.execute("SELECT COUNT(*) FROM registrations").fetchone()[0] == 3


async def test_facilitator_attendance_but_not_registration(harness):
    h, uid = harness, TG["faci"]
    await login(h, "faci")
    await h.send(button_update(uid, "att"))
    assert "att:registration" not in h.fake.last_buttons(uid)
    await h.send(button_update(uid, "att:registration"))
    assert "permission" in h.fake.last_text(uid)
    await h.send(button_update(uid, "att:early_check_out"))
    await h.send(text_update(uid, "02000001, 13/8 9am, Doctor's appointment"))
    assert "checked out of camp early" in h.fake.texts(uid)[-2]


async def test_scoring_undo_and_history(harness):
    h, gm, oc = harness, TG["gm"], TG["oc"]
    await login(h, "gm")
    await login(h, "oc")
    await h.send(button_update(gm, "pts"))
    await h.send(button_update(gm, "pts:add:points"))
    await h.send(text_update(gm, "D1 +50 Won station 3"))
    assert "New total: 50" in h.fake.last_text(gm)
    undo = [b for b in h.fake.last_buttons(gm) if b.startswith("undo:")][0]

    await h.send(button_update(gm, "pts:add:points"))
    await h.send(text_update(gm, "D1 seventy"))
    assert "SUBCLAN AMOUNT" in h.fake.last_text(gm)

    await h.send(button_update(gm, undo))
    assert "now has 0 points" in h.fake.last_text(gm)
    await h.send(button_update(oc, undo))  # the same undo button pressed again by someone else
    assert "already undone" in h.fake.last_text(oc)

    await h.send(button_update(oc, "pts:history"))
    await h.send(text_update(oc, "d1"))
    history = h.fake.last_text(oc)
    assert "Won station 3" in history and "undone by" in history and "Gary Tan" in history
    assert points.total(h.conn, "D1", "points") == 0


async def test_facilitator_sees_own_subclan_points_and_schedule(harness):
    from iconbot import tables
    tables.import_tables(harness.conn, {"timetable": TIMETABLE})
    h, uid = harness, TG["faci"]
    await login(h, "faci")
    points.add(h.conn, person(h.conn, "oc") or roles.login(h.conn, TG["oc"], USERNAMES["oc"]),
               "D1 +12 quiz", "credits")
    await h.send(button_update(uid, "pts:view:credits"))
    assert "D1 has 12 Day 3 credits" in h.fake.last_text(uid)
    await h.send(button_update(uid, "sch"))
    assert h.fake.last_buttons(uid)[:2] == ["sch:0", "sch:1"]
    await h.send(button_update(uid, "sch:0"))
    text = h.fake.last_text(uid)
    assert "Opening ceremony" in text and "Station games" in text and "Level 2" in text


async def test_clan_head_types_a_subclan_and_bad_subclan(harness):
    from iconbot import tables
    tables.import_tables(harness.conn, {"timetable": TIMETABLE})
    h, uid = harness, TG["ch"]
    await login(h, "ch")
    await h.send(button_update(uid, "sch:1"))
    await h.send(text_update(uid, "nowhere"))
    assert "Subclan not found" in h.fake.last_text(uid)
    await h.send(text_update(uid, "o1"))
    assert "Sentosa trip" in h.fake.last_text(uid)


async def test_broadcast_needs_confirmation(harness):
    h, uid = harness, TG["oc"]
    await login(h, "oc")
    await login(h, "fresh")
    await h.send(button_update(uid, "bcast"))
    await h.send(text_update(uid, "Buses leave at 8am <sharp>"))
    assert "Send this to 2 people?" in h.fake.last_text(uid)
    assert h.conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0
    await h.send(button_update(uid, "bcast:send"))
    assert "Queued for 2 people" in h.fake.last_text(uid)
    await h.send(button_update(uid, "bcast:send"))  # a second press does not send again
    assert "Nothing to send" in h.fake.last_text(uid)
    assert h.conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 2


async def test_sentosa_directions_from_shared_location(harness):
    h, uid = harness, TG["fresh"]
    await login(h, "fresh")
    await h.send(location_update(uid, 1.25, 103.81))
    assert "not waiting for a location" in h.fake.last_text(uid)
    await h.send(button_update(uid, "sentosa"))
    await h.send(button_update(uid, "dir:fort_siloso"))
    await h.send(text_update(uid, "where is it"))
    assert "Share Location" in h.fake.last_text(uid)
    await h.send(location_update(uid, 1.25, 103.81))
    url = h.fake.last_buttons(uid)[0]
    assert url.startswith("https://www.google.com/maps/dir/?api=1&origin=1.25,103.81&destination=Fort+Siloso")


async def test_state_and_login_survive_a_restart(harness, tmp_path):
    """A new Application on the same database remembers logins and half-finished input."""
    from iconbot import storage
    from iconbot.config import load_camp
    from iconbot.handlers import build_application
    from tests.conftest import Harness, make_settings
    from tests.fake_telegram import FakeTelegram

    h, uid = harness, TG["oc"]
    await login(h, "oc")
    await h.send(button_update(uid, "att"))
    await h.send(button_update(uid, "att:late_sign_in"))
    await h.app.shutdown()

    settings = make_settings(tmp_path)
    fake = FakeTelegram()
    app = build_application(settings, storage.connect(settings.db_path), load_camp(settings.camp_file),
                            request=fake, run_background=False)
    await app.initialize()
    h2 = Harness(app, fake, app.bot_data["conn"])
    await h2.send(text_update(uid, "02000003"))
    assert "Farah Aziz has successfully checked into camp" in fake.texts(uid)[0]
    await app.shutdown()
    await h.app.initialize()  # so the fixture can shut it down again


async def test_missing_files_and_static_menus(harness):
    h, uid = harness, TG["fresh"]
    await login(h, "fresh")
    await h.send(button_update(uid, "booklet"))
    assert "not available" in h.fake.last_text(uid)
    os.makedirs(h.app.bot_data["assets_dir"], exist_ok=True)
    with open(os.path.join(h.app.bot_data["assets_dir"], "Freshman Handbook.pdf"), "wb") as f:
        f.write(b"%PDF-1.4 test")
    await h.send(button_update(uid, "booklet"))
    assert h.fake.sent_to(uid)[-1][0] == "sendDocument"
    await h.send(button_update(uid, "clubs"))
    assert len(h.fake.last_buttons(uid)) == 15  # 14 clubs + back
    await h.send(button_update(uid, "links"))
    assert "Essential Links" in h.fake.last_text(uid)
    await h.send(button_update(uid, "contacts"))
    assert "No contacts yet" in h.fake.last_text(uid)
    await h.send(button_update(uid, "clans"))
    await h.send(button_update(uid, "clan:DURIO"))
    assert "not available" in h.fake.last_text(uid)
    await h.send(button_update(uid, "nonsense:data"))
    assert "Invalid option" in h.fake.last_text(uid)
    await h.send(button_update(uid, "logout"))
    assert roles.by_telegram_id(h.conn, uid) is None


async def test_long_replies_are_split_under_telegram_limit(harness):
    from iconbot import tables
    rows = [["student_id", "name", "telegram_username", "role", "subclan"]]
    rows += [[f"0400{i:04d}", "Bartholomew Alexander Fitzgerald " + "X" * 20, f"long_{i:03d}", "Freshmen", "D2"]
             for i in range(100)]
    tables.import_tables(harness.conn, {"people": rows})
    h, uid = harness, TG["oc"]
    await login(h, "oc")
    await h.send(button_update(uid, "att:late_sign_in"))
    h.fake.clear()
    await h.send(text_update(uid, " ".join(r[0] for r in rows[1:])))
    texts = h.fake.texts(uid)
    assert len(texts) >= 3 and all(len(t) <= 4096 for t in texts)
    assert sum(t.count("checked into camp") for t in texts) == 100


async def test_subclan_buttons_answer_without_typing(harness):
    from iconbot import tables
    tables.import_tables(harness.conn, {"timetable": TIMETABLE})
    h, uid = harness, TG["oc"]
    await login(h, "oc")
    points.add(h.conn, person(h.conn, "oc"), "D1 +50 Won station 3", "points")
    await h.send(button_update(uid, "pts:view:points"))
    assert h.fake.last_buttons(uid)[:2] == ["pts:view:points:D1", "pts:view:points:O1"]  # clans before staff groups
    await h.send(button_update(uid, "pts:view:points:D1"))
    assert "D1 has 50 points" in h.fake.last_text(uid)
    await h.send(button_update(uid, "pts:history:D1"))
    assert "Won station 3" in h.fake.last_text(uid)
    await h.send(button_update(uid, "sch:0:D1"))
    assert "Opening ceremony" in h.fake.last_text(uid)
    await h.send(button_update(uid, "pts:view:points:ZZ"))  # an old or edited button
    assert "not found" in h.fake.last_text(uid)
    faci = TG["faci"]
    await login(h, "faci")
    await h.send(button_update(faci, "pts:view:points:O1"))  # facilitators still only get their own
    assert "D1 has 50 points" in h.fake.last_text(faci)
    await h.send(button_update(faci, "pts:history:D1"))
    assert "permission" in h.fake.last_text(faci)
