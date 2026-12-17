"""Import/export round trips through CSV files and through a fake Google spreadsheet."""

from iconbot import attendance, points, storage, tables
from tests.conftest import PEOPLE, person
from tests.test_rules import TIMETABLE

BOOKINGS = [
    ["reference", "facility", "facility_type", "date", "start_time", "end_time", "status"],
    ["R1", "SR 2-1", "Seminar Room", "2024-08-12", "09:00", "12:00", "Confirmed"],
]
CONTACTS = [["name", "position", "telegram"], ["Hana Yeo", "HR", "@hana_example"]]


class FakeWorksheet:
    def __init__(self, title):
        self.title, self.values = title, []

    def clear(self):
        self.values = []

    def update(self, values, range_name):
        assert range_name == "A1"
        self.values = [list(map(str, row)) for row in values]

    def get_all_values(self):
        return [list(row) for row in self.values]


class FakeSpreadsheet:
    """The four gspread Spreadsheet methods tables.py uses."""

    def __init__(self):
        self.sheets = []

    def worksheets(self):
        return list(self.sheets)

    def add_worksheet(self, title, rows, cols):
        ws = FakeWorksheet(title)
        self.sheets.append(ws)
        return ws


def filled_db(path):
    conn = storage.connect(path)
    assert tables.import_tables(conn, {"people": PEOPLE, "timetable": TIMETABLE,
                                       "bookings": BOOKINGS, "contacts": CONTACTS}) == []
    conn.execute("UPDATE people SET telegram_id = 101 WHERE student_id = '01000001'")
    oc = conn.execute("SELECT * FROM people WHERE student_id = '01000001'").fetchone()
    attendance.register(conn, oc, "02000001 02000002")
    points.add(conn, oc, "D1 +50 Opening game", "points")
    return conn


def test_csv_round_trip(tmp_path):
    first = tables.export_tables(filled_db(str(tmp_path / "a.db")))
    tables.write_csv_dir(first, str(tmp_path / "csv"))
    fresh = storage.connect(str(tmp_path / "b.db"))
    assert tables.import_tables(fresh, tables.read_csv_dir(str(tmp_path / "csv"))) == []
    second = tables.export_tables(fresh)
    for name in tables.INPUT_TABLES:
        assert second[name] == first[name], name
    assert first["points_totals"] == [["subclan", "currency", "total"], ["D1", "points", "50"]]
    assert len(first["registrations"]) == 3


def test_google_sheets_round_trip_with_fake_spreadsheet(tmp_path):
    first = tables.export_tables(filled_db(str(tmp_path / "a.db")))
    sheet = FakeSpreadsheet()
    tables.write_sheets(first, sheet)
    tables.write_sheets(first, sheet)  # a second export replaces, does not duplicate
    assert sorted(ws.title for ws in sheet.worksheets()) == sorted(first)
    fresh = storage.connect(str(tmp_path / "b.db"))
    assert tables.import_tables(fresh, tables.read_sheets(sheet)) == []
    second = tables.export_tables(fresh)
    for name in tables.INPUT_TABLES:
        assert second[name] == first[name], name
    # Leading zeros in student IDs survive the trip.
    assert second["people"][1][0].startswith("0")


def test_reimporting_people_keeps_telegram_logins(conn):
    before = person(conn, "oc")["telegram_id"]
    renamed = [row[:] for row in PEOPLE]
    renamed[1][1] = "Olivia Chen Wei"
    assert tables.import_tables(conn, {"people": renamed}) == []
    row = conn.execute("SELECT * FROM people WHERE student_id = '01000001'").fetchone()
    assert (row["name"], row["telegram_id"]) == ("Olivia Chen Wei", before)


def test_bad_rows_are_reported_and_skipped(tmp_path):
    conn = storage.connect(str(tmp_path / "c.db"))
    problems = tables.import_tables(conn, {
        "people": [PEOPLE[0], ["123", "Bad Id", "bad_id", "Freshmen", "D1"],
                   ["02000009", "Bad Role", "bad_role", "Wizard", "D1"],
                   ["02000010", "Dup A", "same_name", "Freshmen", "D1"],
                   ["02000011", "Dup B", "same_name", "Freshmen", "D1"],
                   ["02000012", "Fine", "@Fine_User", "freshmen".title(), "d2"]],
        "timetable": [TIMETABLE[0], ["Day 1", "tomorrow 9am", "", "Bad time", ""]],
        "contacts": [["name", "telegram"], ["No position", "@x"]],
    })
    assert len(problems) == 5
    assert [tuple(r) for r in conn.execute("SELECT student_id, telegram_username, subclan FROM people ORDER BY 1")] == [
        ("02000010", "same_name", "D1"), ("02000012", "fine_user", "D2")]
