"""Import and export between SQLite and spreadsheets (CSV files or Google Sheets).

SQLite stays the source of truth. Organisers maintain four input tables
(people, timetable, bookings, contacts) and can import them. Everything the
bot records (registrations, attendance, the points ledger and totals) is
export-only, so an old spreadsheet can never overwrite live points.
"""

import csv
import os
import sqlite3

from .roles import ROLES, STUDENT_ID, USERNAME, clean_username
from .schedule import parse_local
from .storage import transaction

INPUT_TABLES = {
    "people": ["student_id", "name", "telegram_username", "role", "subclan"],
    "timetable": ["day", "starts_at", "subclan", "title", "location"],
    "bookings": ["reference", "facility", "facility_type", "date", "start_time", "end_time", "status"],
    "contacts": ["name", "position", "telegram"],
}

EXPORT_QUERIES = {
    **{name: f"SELECT {', '.join(cols)} FROM {name} ORDER BY 1, 2" for name, cols in INPUT_TABLES.items()},
    "registrations": "SELECT student_id, registered_at, registered_by FROM registrations ORDER BY registered_at, student_id",
    "attendance": "SELECT id, student_id, kind, at, expected_return, reason, recorded_by FROM attendance ORDER BY id",
    "points_ledger": "SELECT id, subclan, currency, delta, reason, scorer, at, undoes FROM points ORDER BY id",
    "points_totals": "SELECT subclan, currency, SUM(delta) AS total FROM points GROUP BY subclan, currency ORDER BY 1, 2",
}


def export_tables(conn: sqlite3.Connection) -> dict[str, list[list[str]]]:
    """Every table as rows of strings, header row first."""
    out = {}
    for name, sql in EXPORT_QUERIES.items():
        cur = conn.execute(sql)
        header = [d[0] for d in cur.description]
        out[name] = [header] + [["" if v is None else str(v) for v in row] for row in cur]
    return out


def _check_row(table: str, row: dict[str, str]) -> str | None:
    """Return an error message for a bad input row, or None if it is fine."""
    if any(not row.get(col) for col in INPUT_TABLES[table] if col not in ("subclan", "location")):
        return "missing a required value"
    if table == "people":
        if not STUDENT_ID.fullmatch(row["student_id"]):
            return "student_id must be 8 digits starting with 0"
        if row["role"] not in ROLES:
            return f"role must be one of {', '.join(ROLES)}"
        if not USERNAME.fullmatch(row["telegram_username"]):
            return "telegram_username is not a valid Telegram username"
        if not row["subclan"]:
            return "missing subclan"
    if table == "timetable":
        try:
            parse_local(row["starts_at"])
        except ValueError:
            return "starts_at must look like 2024-08-12 09:30"
    return None


def import_tables(conn: sqlite3.Connection, tables: dict[str, list[list[str]]]) -> list[str]:
    """Load input tables (header row first). Returns a list of human-readable problems.

    People are upserted by student_id so existing Telegram logins survive.
    Timetable, bookings and contacts are replaced wholesale. Bad rows are
    skipped and reported; one table is loaded in one transaction.
    """
    problems = []
    for table, rows in tables.items():
        if table not in INPUT_TABLES or not rows:
            continue
        header = [h.strip() for h in rows[0]]
        missing = [c for c in INPUT_TABLES[table] if c not in header]
        if missing:
            problems.append(f"{table}: missing columns {missing}; table skipped")
            continue
        good, usernames = [], set()
        for number, values in enumerate(rows[1:], start=2):
            row = {h: (values[i].strip() if i < len(values) else "") for i, h in enumerate(header)}
            if not any(row.values()):
                continue
            if table == "people":
                row["telegram_username"] = clean_username(row["telegram_username"])
                row["subclan"] = row["subclan"].upper()
            if table == "timetable":
                row["subclan"] = row["subclan"].upper()
            error = _check_row(table, row)
            if not error and table == "people":
                if row["telegram_username"] in usernames:
                    error = "telegram_username appears twice"
                usernames.add(row["telegram_username"])
            if error:
                problems.append(f"{table} row {number}: {error}")
            else:
                good.append([row[c] for c in INPUT_TABLES[table]])
        cols = INPUT_TABLES[table]
        with transaction(conn):
            if table == "people":
                conn.executemany(
                    f"INSERT INTO people ({', '.join(cols)}) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(student_id) DO UPDATE SET name = excluded.name, "
                    "telegram_username = excluded.telegram_username, role = excluded.role, "
                    "subclan = excluded.subclan",
                    good,
                )
            else:
                conn.execute(f"DELETE FROM {table}")
                conn.executemany(
                    f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    good,
                )
    return problems


# --- CSV folder -------------------------------------------------------------

def write_csv_dir(tables: dict[str, list[list[str]]], folder: str) -> None:
    os.makedirs(folder, exist_ok=True)
    for name, rows in tables.items():
        with open(os.path.join(folder, f"{name}.csv"), "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(rows)


def read_csv_dir(folder: str) -> dict[str, list[list[str]]]:
    tables = {}
    for name in INPUT_TABLES:
        path = os.path.join(folder, f"{name}.csv")
        if os.path.exists(path):
            with open(path, newline="", encoding="utf-8-sig") as f:
                tables[name] = list(csv.reader(f))
    return tables


# --- Google Sheets (optional) ----------------------------------------------

def open_spreadsheet(credentials_file: str, spreadsheet: str):
    """Open a Google spreadsheet by key or title with a service-account file."""
    import gspread  # imported here so the bot never needs Google to run

    client = gspread.service_account(filename=credentials_file)
    try:
        return client.open_by_key(spreadsheet)
    except gspread.SpreadsheetNotFound:
        return client.open(spreadsheet)


def write_sheets(tables: dict[str, list[list[str]]], spreadsheet) -> None:
    """One worksheet per table, named after it; existing contents are replaced."""
    existing = {ws.title: ws for ws in spreadsheet.worksheets()}
    for name, rows in tables.items():
        ws = existing.get(name) or spreadsheet.add_worksheet(
            title=name, rows=max(len(rows), 1), cols=max(len(rows[0]), 1))
        ws.clear()
        ws.update(values=rows, range_name="A1")


def read_sheets(spreadsheet) -> dict[str, list[list[str]]]:
    existing = {ws.title: ws for ws in spreadsheet.worksheets()}
    return {name: existing[name].get_all_values() for name in INPUT_TABLES if name in existing}
