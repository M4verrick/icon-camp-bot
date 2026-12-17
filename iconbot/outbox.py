"""Sending many messages without breaking Telegram's rate limits.

Broadcasts and reminders are written to the `outbox` table first, then sent
at a steady pace by `drain`. Telegram allows roughly 30 messages a second per
bot; we default to 25. If Telegram still answers "retry after N seconds", we
wait N seconds and carry on. Because the queue is in SQLite, a restart resumes
where it stopped instead of losing or repeating the broadcast.
"""

import asyncio
import sqlite3
from datetime import timedelta

from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter

from .roles import require
from .storage import stamp, transaction

MAX_ATTEMPTS = 5


def queue_broadcast(conn: sqlite3.Connection, actor, text: str) -> int:
    """Queue `text` for everyone who has logged in. Returns the number queued."""
    require(actor, "broadcast")
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO outbox (telegram_id, text, created_at) "
            "SELECT telegram_id, ?, ? FROM people WHERE telegram_id IS NOT NULL",
            (text, stamp()),
        )
    return cur.rowcount


def audience_size(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM people WHERE telegram_id IS NOT NULL").fetchone()[0]


def _mark(conn, row_id, status, error=""):
    conn.execute(
        "UPDATE outbox SET status = ?, error = ?, attempts = attempts + 1 WHERE id = ?",
        (status, error[:200], row_id),
    )


async def drain(bot, conn: sqlite3.Connection, rate: float = 25, sleep=asyncio.sleep, batch: int = 200) -> int:
    """Send pending outbox messages at most `rate` per second. Returns how many were sent."""
    sent = 0
    rows = conn.execute(
        "SELECT id, telegram_id, text, attempts FROM outbox WHERE status = 'pending' ORDER BY id LIMIT ?",
        (batch,),
    ).fetchall()
    for row in rows:
        try:
            await bot.send_message(row["telegram_id"], row["text"], parse_mode=None)
        except RetryAfter as exc:
            wait = exc.retry_after
            if isinstance(wait, timedelta):
                wait = wait.total_seconds()
            await sleep(float(wait))
            return sent  # this row stays pending and is retried first next time
        except Forbidden as exc:  # the person blocked the bot or never started it
            _mark(conn, row["id"], "blocked", str(exc))
        except BadRequest as exc:  # e.g. chat not found: retrying will not help
            _mark(conn, row["id"], "failed", str(exc))
        except NetworkError as exc:  # temporary; try again later, but not forever
            status = "failed" if row["attempts"] + 1 >= MAX_ATTEMPTS else "pending"
            _mark(conn, row["id"], status, str(exc))
            return sent
        else:
            _mark(conn, row["id"], "sent")
            sent += 1
        await sleep(1 / rate)
    return sent


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    return dict(conn.execute("SELECT status, COUNT(*) FROM outbox GROUP BY status").fetchall())
