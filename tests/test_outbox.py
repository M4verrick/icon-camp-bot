"""Broadcast queue: pacing, Telegram 'retry after', blocked users, restart."""

from telegram import Bot

from iconbot import outbox, storage
from tests.conftest import TG, person
from tests.fake_telegram import FakeTelegram

TOO_MANY = (429, {"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 7",
                  "parameters": {"retry_after": 7}})
BLOCKED = (403, {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"})


class FakeClock:
    """Replaces asyncio.sleep so tests run instantly but pacing is still measured."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


async def make_bot(fake):
    bot = Bot("123456:TEST-TOKEN-NOT-REAL", request=fake, get_updates_request=fake)
    await bot.initialize()
    return bot


async def test_broadcast_is_paced_and_handles_429_and_blocked_users(conn):
    fake, clock = FakeTelegram(), FakeClock()
    fake.errors[TG["fresh"]] = [TOO_MANY]
    fake.errors[TG["fresh2"]] = [BLOCKED]
    bot = await make_bot(fake)
    assert outbox.queue_broadcast(conn, person(conn, "oc"), "Dinner is at 7pm") == len(TG)

    total = 0
    for _ in range(5):
        total += await outbox.drain(bot, conn, rate=25, sleep=clock.sleep)
    assert total == len(TG) - 1
    assert outbox.counts(conn) == {"sent": len(TG) - 1, "blocked": 1}
    assert 7 in clock.sleeps  # waited exactly as long as Telegram asked
    assert all(s == 1 / 25 for s in clock.sleeps if s != 7)
    sends = [p for n, p in fake.calls if n == "sendMessage"]
    assert len(sends) == len(TG) - 1 and sends[0]["text"] == "Dinner is at 7pm"


async def test_queue_survives_restart(conn, tmp_path):
    outbox.queue_broadcast(conn, person(conn, "oc"), "Lights out at 11pm")
    fake, clock = FakeTelegram(), FakeClock()
    bot = await make_bot(fake)
    await outbox.drain(bot, conn, sleep=clock.sleep, batch=3)  # the bot "crashes" after 3 messages
    conn.close()

    reopened = storage.connect(str(tmp_path / "test.db"))
    await outbox.drain(bot, reopened, sleep=clock.sleep)
    chats = [p["chat_id"] for n, p in fake.calls if n == "sendMessage"]
    assert sorted(chats) == sorted(TG.values())  # everyone exactly once
