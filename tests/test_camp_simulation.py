"""A simulated camp: 500 invented freshmen plus staff, driven through the real handlers.

Run with `pytest tests/test_camp_simulation.py -s` to see the measured numbers.
All names are made up; Telegram is the fake transport, so nothing is sent anywhere.
"""

import asyncio
import json
import random
import time
from datetime import datetime

from iconbot import attendance, outbox, points, schedule, tables
from iconbot.storage import SGT
from tests.conftest import Harness, make_settings
from tests.fake_telegram import FakeTelegram, button_update, text_update
from tests.test_outbox import BLOCKED, TOO_MANY, FakeClock

FIRST = ["Aiden", "Bella", "Caleb", "Dina", "Ethan", "Faye", "Gavin", "Hana", "Ivan", "Jia", "Kai", "Lena",
         "Marcus", "Nora", "Owen", "Priya", "Quinn", "Rui", "Sara", "Theo", "Uma", "Vera", "Wei", "Xin", "Yusuf"]
LAST = ["Ang", "Bala", "Chua", "Das", "Eng", "Foo", "Goh", "Ho", "Ismail", "Jones", "Koh", "Lee", "Menon",
        "Ng", "Ong", "Pillai", "Quek", "Rao", "Soh", "Tan"]
CLAN_LETTERS = "DOMQ"
SUBCLANS = [f"{c}{n}" for c in CLAN_LETTERS for n in range(1, 6)]  # 20 subclans


def invent_camp():
    rng = random.Random(2024)
    rows = [["student_id", "name", "telegram_username", "role", "subclan"]]
    staff = ([("OC", "OC")] * 2 + [("Game Master", "GM")] * 4 + [("Clan Head", "CH")] * 4
             + [("Facilitator", s) for s in SUBCLANS])
    for i, (role, sub) in enumerate(staff):
        rows.append([f"0100{i:04d}", f"{rng.choice(FIRST)} {rng.choice(LAST)}", f"staff_{i:03d}", role, sub])
    for i in range(500):
        rows.append([f"0300{i:04d}", f"{rng.choice(FIRST)} {rng.choice(LAST)}", f"camper_{i:03d}",
                     "Freshmen", SUBCLANS[i % len(SUBCLANS)]])
    return rows


class TimedFake(FakeTelegram):
    """Records the (fake) clock time of every sendMessage, to check the pace."""

    def __init__(self, clock):
        super().__init__()
        self.clock, self.send_times = clock, []

    async def do_request(self, url, method, request_data=None, **kw):
        status, body = await super().do_request(url, method, request_data, **kw)
        if url.endswith("sendMessage") and status == 200:
            self.send_times.append(self.clock.now)
        return status, body


def busiest_second(times):
    times = sorted(times)
    best, j = 0, 0
    for i, t in enumerate(times):
        while times[j] <= t - 1.0 + 1e-9:  # tolerance for float rounding of 1/25 steps
            j += 1
        best = max(best, i - j + 1)
    return best


async def test_simulated_camp_of_500(tmp_path):
    from iconbot import storage
    from iconbot.config import load_camp
    from iconbot.handlers import build_application

    started = time.perf_counter()
    rng = random.Random(7)
    settings = make_settings(tmp_path)
    conn = storage.connect(settings.db_path)
    people = invent_camp()
    assert tables.import_tables(conn, {"people": people, "timetable": [
        ["day", "starts_at", "subclan", "title", "location"],
        ["Day 1", "2024-08-12 09:00", "", "Opening ceremony", "Hall"],
        *[["Day 1", "2024-08-12 10:00", s, "Station games", f"Room {k}"] for k, s in enumerate(SUBCLANS)],
    ]}) == []
    clock = FakeClock()
    fake = TimedFake(clock)
    app = build_application(settings, conn, load_camp(settings.camp_file), request=fake, run_background=False)
    await app.initialize()
    h = Harness(app, fake, conn)
    updates = 0
    latencies = []

    async def send(u):
        nonlocal updates
        t0 = time.perf_counter()
        await h.send(u)
        latencies.append(time.perf_counter() - t0)
        updates += 1

    # 1. Everyone logs in (/start, Login, Begin). Telegram ids are 10_000 + row number.
    users = {row[0]: (10_000 + n, row[2]) for n, row in enumerate(people[1:])}
    for sid, (uid, uname) in users.items():
        await send(text_update(uid, "/start", uname))
        await send(button_update(uid, "login", uname))
        await send(button_update(uid, "begin", uname))
    linked = conn.execute("SELECT COUNT(*) FROM people WHERE telegram_id IS NOT NULL").fetchone()[0]

    # 2. Two OCs register 450 freshmen in batches of 50 at two desks; 25 IDs per batch are sent twice.
    fresh_ids = [r[0] for r in people[1:] if r[3] == "Freshmen"]
    oc_ids = [r[0] for r in people[1:] if r[3] == "OC"]
    for b in range(9):
        for k, oc in enumerate(oc_ids):
            batch = fresh_ids[b * 50 + k * 25: (b + 1) * 50]  # the second desk repeats 25 IDs
            uid = users[oc][0]
            await send(button_update(uid, "att:registration"))
            await send(text_update(uid, " ".join(batch)))
    registered = conn.execute("SELECT COUNT(*) FROM registrations").fetchone()[0]

    # 3. Facilitators sign in latecomers and check some people out early.
    facis = {r[4]: r[0] for r in people[1:] if r[3] == "Facilitator"}
    late = fresh_ids[450:480]
    subclan_of = {r[0]: r[4] for r in people[1:]}
    for sid in late:
        uid = users[facis[subclan_of[sid]]][0]
        await send(button_update(uid, "att:late_sign_in"))
        await send(text_update(uid, sid))
    early = rng.sample(fresh_ids[:450], 12)
    for sid in early:
        uid = users[facis["D1"]][0]
        await send(button_update(uid, "att:early_check_out"))
        await send(text_update(uid, f"{sid}, 13/8 9am, Medical appointment"))

    # 4. Four game masters score at the same time (interleaved on the event loop), 60 entries each.
    gms = [r[0] for r in people[1:] if r[3] == "Game Master"]
    expected = {s: 0 for s in SUBCLANS}
    scripts = []
    for g in gms:
        uid = users[g][0]
        script = []
        for _ in range(60):
            sub, amount = rng.choice(SUBCLANS), rng.randint(-20, 80) or 5
            expected[sub] += amount
            script += [button_update(uid, "pts:add:points"), text_update(uid, f"{sub} {amount:+d} station")]
        scripts.append(script)

    async def play(script):
        for u in script:
            await send(u)
            await asyncio.sleep(0)  # let the other scorers interleave

    await asyncio.gather(*(play(s) for s in scripts))
    # Undo five entries; their amounts come off the expected totals.
    for row in conn.execute("SELECT id, subclan, delta, scorer FROM points ORDER BY RANDOM() LIMIT 5").fetchall():
        await send(button_update(users[row["scorer"]][0], f"undo:{row['id']}"))
        expected[row["subclan"]] -= row["delta"]
    points_ok = all(points.total(conn, s, "points") == expected[s] for s in SUBCLANS)

    # 5. 100 freshmen type nonsense or press buttons they should not have.
    for sid in rng.sample(fresh_ids, 100):
        uid, uname = users[sid]
        await send(rng.choice([text_update(uid, "give me points", uname), button_update(uid, "pts:add:points", uname),
                               button_update(uid, "att:registration", uname), button_update(uid, "zzz", uname)]))
    leaked = conn.execute("SELECT COUNT(*) FROM points").fetchone()[0] != 4 * 60 + 5

    # 6. Strength must match what happened above.
    oc_row = conn.execute("SELECT * FROM people WHERE student_id = ?", (oc_ids[0],)).fetchone()
    groups = attendance.strength(conn, oc_row, load_camp(settings.camp_file)["clans"])
    present = sum(p for subs in groups.values() for _, p, _ in subs)

    # 7. A reminder and a broadcast go to everyone through the paced outbox, with Telegram
    #    asking us to slow down three times and five people having blocked the bot.
    clock_start = clock.now
    reminders = schedule.queue_due_reminders(conn, 15, datetime(2024, 8, 12, 8, 50, tzinfo=SGT))
    oc_uid = users[oc_ids[0]][0]
    await send(button_update(oc_uid, "bcast"))
    await send(text_update(oc_uid, "Dinner moved to 7:30pm at the Hall."))
    await send(button_update(oc_uid, "bcast:send"))
    tg_ids = [uid for uid, _ in users.values()]
    for uid in rng.sample(tg_ids, 3):
        fake.errors[uid] = [TOO_MANY]
    for uid in rng.sample(tg_ids, 5):
        fake.errors.setdefault(uid, []).append(BLOCKED)
    fake.send_times.clear()
    rounds = 0
    while conn.execute("SELECT COUNT(*) FROM outbox WHERE status = 'pending'").fetchone()[0] and rounds < 100:
        await outbox.drain(app.bot, conn, rate=settings.broadcast_rate, sleep=clock.sleep)
        rounds += 1
    status = outbox.counts(conn)
    await app.shutdown()

    results = {
        "people": len(people) - 1,
        "freshmen": len(fresh_ids),
        "logged_in": linked,
        "registered_after_desks": registered,
        "present_in_strength_report": present,
        "points_entries": 4 * 60 + 5,
        "points_totals_match": points_ok,
        "refused_actions_changed_data": leaked,
        "reminder_messages_queued": reminders,
        "outbox_status": status,
        "outbox_simulated_seconds": round(clock.now - clock_start, 1),
        "busiest_second_messages": busiest_second(fake.send_times),
        "updates_processed": updates,
        "median_handler_ms": round(sorted(latencies)[len(latencies) // 2] * 1000, 2),
        "p95_handler_ms": round(sorted(latencies)[int(len(latencies) * 0.95)] * 1000, 2),
        "wall_seconds": round(time.perf_counter() - started, 1),
    }
    print("\nSIMULATION " + json.dumps(results, indent=2))

    assert linked == 530
    assert registered == 450
    assert present == 450 + 30 - 12  # registered + late sign-ins - early check-outs (staff were not registered)
    assert points_ok and not leaked
    assert reminders == 530
    assert status == {"sent": 2 * 530 - 5, "blocked": 5}
    assert results["busiest_second_messages"] <= 25
