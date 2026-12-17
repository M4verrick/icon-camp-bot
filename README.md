# ICON Camp Bot

A Telegram bot for a university orientation camp of 500+ people. Freshmen, facilitators, clan heads, game masters and the organising committee (OC) each log in with their Telegram username and get the menu for their role: attendance, subclan points, the camp timetable, reminders, venue bookings, contacts and camp guides.

**Project:** started in July 2024 as a solo project for ICON Camp 2024 (first commit 5 July 2024; see the git history). It was extended in 2026: the single `bot.py` (Pyrogram + Google Sheets) was split into modules on python-telegram-bot with SQLite storage, plus the fixes, tests, Docker setup and docs described below. The 2026 parts did not exist in 2024.

## What it does

Every feature of the 2024 bot, and what happens to it now:

| Feature (2024) | Who | Now |
|---|---|---|
| Log in by Telegram username against the masterlist; storyline greeting; log out | everyone | Kept. The login is stored in SQLite, so a restart no longer logs everyone out. |
| Clan pictures before login | everyone | Kept (pictures go in `assets/`). |
| Registration of student IDs | OC, Game Master | Kept. Duplicates are reported, never recorded twice. The role is checked when the IDs are submitted, not only when the button is shown. |
| Late sign-in (registers if needed) and early check-out with return time and reason | Facilitator, Clan Head, OC, Game Master | Kept. Reasons may now contain commas. |
| Camp strength: present / total per subclan, grouped by clan | OC, Game Master | Kept. Computed from the bot's own records instead of a spreadsheet formula. |
| Cumulative subclan points and Day 3 credits (facilitators see their own subclan; others pick or type one) | Facilitator, Clan Head, OC (Game Master added) | Kept. Totals come from a points ledger. |
| Day 1 / Day 3 station schedule per subclan | Facilitator, Clan Head, OC (Game Master added) | Kept. Days come from the imported timetable. |
| Venue bookings browsed by month, date and facility type, 5 per page | OC | Kept. |
| Facilitator / freshman booklet PDF | Facilitator, Freshmen | Kept (PDFs go in `assets/`). |
| Important contacts by position | everyone | Kept. Positions come from the contacts table. |
| Sentosa guide: Fort Siloso map, directions from a shared location | everyone | Kept. |
| ICON clubs, essential links, food in SMU, campus map | everyone | Kept. A club button now opens the club's page; the 2024 bot scraped that page live, which broke whenever the page changed. |

New in 2026:

- **Scoring by game masters and the OC**, with an audit trail (Points History) and an **Undo** button. Points are an append-only ledger and an undo is a reversing entry. Only the scorer or an OC can undo an entry, and only once.
- **Broadcasts** from the OC to everyone who has logged in, with a confirmation step, sent at a safe pace.
- **Timetable reminders** 15 minutes before each item, in Singapore time, to the subclan concerned or to everyone.
- **Google Sheets is optional.** SQLite is the source of truth; organisers can import their sheets and export everything back.
- Backup and restore commands, Docker with a health check, and tests.

## Set up (for the owner)

1. **Create the bot.** In Telegram, open `@BotFather`, send `/newbot`, pick a name and a username ending in `bot`. BotFather replies with a token like `123456789:AA...`. Keep it secret.
2. **Configure.** `cp .env.example .env` and put the token after `BOT_TOKEN=`.
3. **Load the camp data.** Fill in the four CSV files (same columns as in `examples/`) and import them:

   ```sh
   docker compose build
   docker compose run --rm -v "$PWD/examples:/import:ro" bot python -m iconbot import-csv /import
   ```

   Every OC must be in `people.csv` with role `OC`. Roles are `Freshmen`, `Facilitator`, `Clan Head`, `Game Master` and `OC`. Subclans start with their clan's letter (`D1`, `O2`, ...); `OC`, `GM`, `CH` and `MC` are staff groups. Times in `timetable.csv` are Singapore time.
4. **Run.** `docker compose up -d`, then send `/start` to your bot. `docker compose logs -f bot` shows what it is doing; `docker compose ps` shows the health status.
5. Put the booklets, maps and clan pictures in `assets/` (file names are in `assets/README.md`) and rebuild.

Links, clubs, clan names, Sentosa destinations and the storyline are in `camp.toml`.

## Run without Docker

Python 3.12:

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m iconbot import-csv examples
BOT_TOKEN=your-token .venv/bin/python -m iconbot run
```

The database is `data/iconbot.db` unless `DB_PATH` says otherwise. `python -m iconbot --help` lists every command.

## Test

```sh
.venv/bin/python -m pytest -q
```

70 tests, no network. Telegram is replaced by a fake at the HTTP layer, so the real handlers run unchanged. `pytest tests/test_camp_simulation.py -s` prints the simulated camp's numbers.

### Simulated camp (measured 16 December 2026 on a MacBook, Python 3.12)

500 invented freshmen and 30 invented staff, driven through the real handlers: everyone logs in; two OC desks register 450 people, with 25 IDs in every batch sent by both desks; facilitators sign in 30 latecomers and check 12 people out; four game masters score 240 entries interleaved, then 5 are undone; 100 freshmen type nonsense or press buttons they should not have; a reminder and a broadcast go to all 530 while the fake Telegram answers "retry after 7 seconds" three times and 5 people have blocked the bot.

| Measure | Result |
|---|---|
| Logged in / registered / present in the strength report | 530 / 450 / 468 (all as expected) |
| Points totals equal what was scored minus the undos | yes, for all 20 subclans |
| Refused freshman actions that changed any data | none |
| Outbox: sent / blocked | 1,055 / 5 (of 2 × 530 messages) |
| Most messages in any one second | 25 (limit set to 25; Telegram allows about 30) |
| Simulated time to deliver 1,060 messages | 63.4 s (42.4 s of pacing plus three 7 s waits) |
| Updates processed; median / 95th percentile handler time | 2,298; 0.43 ms / 0.74 ms |

Handler times leave out real network time to Telegram, which will dominate in practice.

## Backup and restore

```sh
docker compose exec bot python -m iconbot backup /data/backups/day1.db   # safe while the bot runs
docker compose cp bot:/data/backups/day1.db ./                           # copy it off the server
docker compose stop bot
docker compose run --rm bot python -m iconbot restore /data/backups/day1.db
docker compose start bot
```

Backups use SQLite's online backup and are integrity-checked. `restore` refuses a file that is damaged or is not this bot's database. Both were tested in the container: a restore took the D1 total from 1,025 back to the backed-up 25, and a junk file was refused with the live data kept.

## Google Sheets (optional)

Create a Google service account, share the spreadsheet with its email address, mount the key file into the container and set `GOOGLE_CREDENTIALS_FILE` and `GOOGLE_SPREADSHEET` (key or title). Then:

```sh
python -m iconbot import-sheets   # reads the worksheets people, timetable, bookings, contacts
python -m iconbot export-sheets   # writes every table, one worksheet each
```

Only the four input tables are imported. Registrations, attendance and the points ledger are export-only, so an old sheet can never overwrite live points. The Sheets code is tested against a fake spreadsheet; it has not been run against a real Google account.

## Limits

- Not run against the real Telegram or Google services; all tests use fakes.
- Login trusts the Telegram username on the masterlist. Someone who takes over a username before its owner logs in could log in as them; after the first login the account's numeric id is what counts. If a link is wrong, correct the masterlist and ask the person to log out and in.
- People removed from the masterlist are not deleted on re-import (their attendance would be orphaned); change their role instead.
- One bot process. SQLite handles several writers safely (tested with threads), but the bot is not meant to run as several copies.
- `/start` shows the login menu but keeps the login; Log Out unlinks the account and stops reminders.
