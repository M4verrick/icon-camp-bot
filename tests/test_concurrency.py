"""Two scorers (and two registration desks) writing at the same moment.

Each thread uses its own SQLite connection to the same file, which is how two
bot processes, or a bot and a command-line import, would meet in real life.
"""

import threading

from iconbot import attendance, points, storage
from iconbot.roles import Denied
from tests.conftest import person


def run_together(workers):
    start = threading.Barrier(len(workers))
    errors = []

    def wrap(fn):
        def go():
            start.wait()
            try:
                fn()
            except Exception as exc:  # surfaced to the test below
                errors.append(exc)
        return go

    threads = [threading.Thread(target=wrap(w)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


def test_two_scorers_adding_at_once_lose_nothing(conn, tmp_path):
    db = str(tmp_path / "test.db")
    rounds = 300

    def scorer(key, amount):
        def go():
            c = storage.connect(db)
            actor = person(c, key)
            for i in range(rounds):
                points.add(c, actor, f"D1 +{amount} round {i}", "points", source=f"{key}:{i}")
            c.close()
        return go

    assert run_together([scorer("gm", 3), scorer("gm2", 5), scorer("oc", 7)]) == []
    assert points.total(conn, "D1", "points") == rounds * (3 + 5 + 7)
    assert conn.execute("SELECT COUNT(*) FROM points").fetchone()[0] == rounds * 3


def test_two_people_undoing_the_same_entry_only_one_wins(conn, tmp_path):
    db = str(tmp_path / "test.db")
    entry = points.add(conn, person(conn, "gm"), "D1 +40 relay", "points")[0]
    results = []

    def undoer(key):
        def go():
            c = storage.connect(db)
            try:
                points.undo(c, person(c, key), entry)
                results.append("ok")
            except Denied:
                results.append("refused")
            c.close()
        return go

    assert run_together([undoer("gm"), undoer("oc")]) == []
    assert sorted(results) == ["ok", "refused"]
    assert points.total(conn, "D1", "points") == 0


def test_two_desks_registering_the_same_people(conn, tmp_path):
    db = str(tmp_path / "test.db")
    outcomes = []

    def desk(key):
        def go():
            c = storage.connect(db)
            outcomes.append(attendance.register(c, person(c, key), "02000001 02000002 02000003"))
            c.close()
        return go

    assert run_together([desk("oc"), desk("gm")]) == []
    added = sum(len(a) for a, _ in outcomes)
    dupes = sum(len(d) for _, d in outcomes)
    assert (added, dupes) == (3, 3)
    assert conn.execute("SELECT COUNT(*) FROM registrations").fetchone()[0] == 3
