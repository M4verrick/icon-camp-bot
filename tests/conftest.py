import os
import sys

import pytest
from telegram import Update

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from iconbot import storage, tables  # noqa: E402
from iconbot.config import Settings, load_camp  # noqa: E402
from iconbot.handlers import build_application  # noqa: E402
from tests.fake_telegram import FakeTelegram  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Fictional people. Telegram ids are the numbers used by the fake transport.
PEOPLE = [
    ["student_id", "name", "telegram_username", "role", "subclan"],
    ["01000001", "Olivia Chen", "oc_olivia", "OC", "OC"],
    ["01000002", "Gary Tan", "gm_gary", "Game Master", "GM"],
    ["01000003", "Grace Lim", "gm_grace", "Game Master", "GM"],
    ["01000004", "Faisal Rahman", "faci_faisal", "Facilitator", "D1"],
    ["01000005", "Clara Ho", "ch_clara", "Clan Head", "CH"],
    ["02000001", "Fiona Ng", "fresh_fiona", "Freshmen", "D1"],
    ["02000002", "Felix Goh", "fresh_felix", "Freshmen", "D1"],
    ["02000003", "Farah Aziz", "fresh_farah", "Freshmen", "O1"],
]
TG = {"oc": 101, "gm": 102, "gm2": 103, "faci": 104, "ch": 105, "fresh": 106, "fresh2": 107, "fresh3": 108}
USERNAMES = {k: PEOPLE[i + 1][2] for i, k in enumerate(TG)}


def load_people(conn, link=True):
    assert tables.import_tables(conn, {"people": PEOPLE}) == []
    if link:
        for key, tid in TG.items():
            conn.execute("UPDATE people SET telegram_id = ? WHERE telegram_username = ?", (tid, USERNAMES[key]))


def person(conn, key):
    return conn.execute("SELECT * FROM people WHERE telegram_id = ?", (TG[key],)).fetchone()


@pytest.fixture
def conn(tmp_path):
    c = storage.connect(str(tmp_path / "test.db"))
    load_people(c)
    yield c
    c.close()


def make_settings(tmp_path, **overrides):
    values = dict(bot_token="123456:TEST-TOKEN-NOT-REAL", db_path=str(tmp_path / "bot.db"),
                  camp_file=os.path.join(ROOT, "camp.toml"), assets_dir=str(tmp_path / "assets"),
                  reminder_lead_minutes=15, broadcast_rate=25, google_credentials_file="",
                  google_spreadsheet="")
    values.update(overrides)
    return Settings(**values)


class Harness:
    """Runs the real Application against FakeTelegram."""

    def __init__(self, app, fake, conn):
        self.app, self.fake, self.conn = app, fake, conn

    async def send(self, update_dict):
        await self.app.process_update(Update.de_json(update_dict, self.app.bot))


@pytest.fixture
async def harness(tmp_path):
    settings = make_settings(tmp_path)
    c = storage.connect(settings.db_path)
    load_people(c, link=False)
    fake = FakeTelegram()
    app = build_application(settings, c, load_camp(settings.camp_file), request=fake, run_background=False)
    await app.initialize()
    yield Harness(app, fake, c)
    await app.shutdown()
    c.close()
