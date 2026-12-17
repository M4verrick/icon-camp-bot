# AGENTS.md

Telegram bot for ICON Camp (python-telegram-bot 22, SQLite). Started July 2024; extended 2026. Read `README.md` and `docs/WALKTHROUGH.md` first.

- Layout: `iconbot/handlers.py` (Telegram only), rules in `roles.py`, `attendance.py`, `points.py`, `schedule.py`, `outbox.py`; schema and backup in `storage.py`; spreadsheets in `tables.py`; content in `camp.toml`.
- Every organiser action must call `require(person, permission)` inside the rule, and the permission must be listed in `roles.PERMISSIONS`.
- Points are append-only. Never UPDATE or DELETE `points` rows; undo adds a reversing row.
- Test: `.venv/bin/python -m pytest -q` (Python 3.12). Tests must never reach the real Telegram or Google: use `tests/fake_telegram.py` and the fake spreadsheet in `tests/test_tables.py`.
- Dependencies are pinned with hashes: edit `requirements.in` / `requirements-dev.in`, then `uv pip compile --generate-hashes --python-version 3.12`.
- Docker: compose project `iconbot`, no ports, non-root user, data in the `data` volume. Stop containers after testing.
- Never commit `.env`, service-account keys, `*.session` or databases. Use fictional people and `example.test`-style data in tests and examples.
