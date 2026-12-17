# How the ICON Camp Bot works

## The pieces

```
Telegram ──> handlers.py ──> rules ──────────────> storage.py (SQLite)
             menus, buttons   roles.py               one file: data/iconbot.db
             typed replies    attendance.py
                              points.py          tables.py: CSV / Google Sheets
                              schedule.py        import and export
             background loop: reminders -> outbox.py -> Telegram (paced)
```

- **`handlers.py`** is the only file that knows about Telegram. It turns a button press or a typed message into a call to a rule, and the result into a reply.
- **Rules** (`roles.py`, `attendance.py`, `points.py`, `schedule.py`, `outbox.py`) take a database connection and the person acting. Each one starts with `require(person, "permission")`, so the role check lives next to the action, not only in the menu.
- **`storage.py`** holds the whole schema, the transaction helper, backup and restore.
- **`tables.py`** moves data between SQLite and spreadsheets.
- **`camp.toml`** holds content organisers may change: links, clubs, clans, destinations, storyline.

## A typical flow: a game master adds points

1. The game master presses *Points Matters → Add Points*. `on_button` looks up who they are by their Telegram id, checks the `score` permission and saves "waiting for `score:points`" in the `chat_state` table.
2. They type `D1 +50 Won station 3`. `on_text` reads the saved state and calls `points.add`.
3. `points.add` checks the role again, validates the text with one regular expression, then inside `BEGIN IMMEDIATE` inserts one ledger row. The row carries `source = chat:message`, which is unique, so if Telegram delivers the same message twice it is counted once.
4. The reply shows the new total and an Undo button carrying the entry's id.

## Main decisions

- **python-telegram-bot instead of Pyrogram.** Pyrogram's last release was April 2023, and it logs in through Telegram's user API, which needs an `api_id` and `api_hash` from my.telegram.org on top of the bot token, plus a session file. python-telegram-bot is actively maintained, needs only the bot token, and is what the owner's other bots use.
- **SQLite as the source of truth.** The 2024 bot read and wrote Google Sheets cell by cell for every action, was subject to Google's per-minute quotas, and needed a Google account to run at all. SQLite is a single file, needs no server, survives restarts and supports transactions. Sheets became an optional import/export.
- **Points as an append-only ledger.** A total is `SUM(delta)`. Nothing is overwritten, so two scorers at once cannot lose each other's points, every change has a who/when/why (the audit trail), and undo is just a reversing row. `UNIQUE(undoes)` makes a second undo of the same entry impossible even in a race.
- **A durable outbox for broadcasts and reminders.** Messages are written to a table first and sent at 25 per second by one loop. A "retry after" reply makes the loop wait as told; a blocked user is marked and skipped. After a crash, unsent rows are still there.
- **Reminders are queued in the same transaction that marks them sent**, so a restart cannot queue one twice.
- **Fixed UTC+8 for Singapore.** Singapore has had no daylight saving since 1982, so a fixed offset is exact and the container needs no time-zone database.
- **State in the database.** Logins and "what this chat is typing next" were Python dictionaries in 2024 and vanished on restart. Now they are rows.
- **No hard-coded people or chat ids.** Roles come from the imported masterlist; the token comes from `.env`.

## Testing approach

- Rules are tested directly against a temporary SQLite file.
- Concurrency tests start threads behind a barrier, each with its own connection to the same file, and check that no points or registrations are lost or doubled.
- Conversation tests run the real `Application` and handlers. Only the HTTP layer is swapped for `tests/fake_telegram.py`, a subclass of python-telegram-bot's `BaseRequest`, which records every call and can answer with Telegram's 429 and 403 errors.
- The simulated camp runs 500 invented freshmen through the handlers and checks the totals, then measures pacing with a fake clock.

## Likely interview questions

1. **Why did you move off Google Sheets as the database?** Every button press was several network calls to Google, the lock file was check-then-create (two writers could both take it), and the bot could not run without a Google account. SQLite gives transactions and constraints locally; Sheets stays as an export so organisers keep their spreadsheet.
2. **How do you stop two scorers overwriting each other?** There is nothing to overwrite: each score is a new row, written inside `BEGIN IMMEDIATE`, and totals are sums. A test runs three scorer threads 300 times each and checks the exact total.
3. **How does undo work, and can it be abused?** Undo inserts the opposite amount with `undoes = id`. Only the original scorer or an OC may do it, an undo cannot be undone, and the unique constraint stops a double undo even when two people press it at once.
4. **How do you avoid Telegram's rate limits for 500 people?** Broadcasts go into an outbox table and one loop sends 25 a second. If Telegram still says "retry after N", the loop sleeps N seconds and resumes with the same message. The simulation measured at most 25 sends in any second.
5. **What happens if the bot restarts mid-camp?** Logins, half-typed actions, unsent messages and sent reminders are all in SQLite, so it carries on. A test restarts the application in the middle of a late sign-in.
6. **How are permissions enforced?** One table maps each permission to roles. Menus use it to hide buttons, and every rule calls `require()` again, so pressing an old button or typing into a stale prompt is refused. Tests try every organiser action as a freshman.
7. **How did you test without contacting Telegram?** By subclassing the library's request class. Everything above it, including parsing updates and building replies, is the real code.
8. **How do you back up a database the bot is using?** With SQLite's online backup API, then an integrity check on the copy. Restore checks the file is intact and is this bot's schema before replacing the live database.
