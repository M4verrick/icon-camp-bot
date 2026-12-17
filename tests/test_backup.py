"""Backup and restore, including refusing a damaged file."""

import pytest

from iconbot import points, storage
from tests.conftest import person


def test_backup_then_restore_brings_back_points(conn, tmp_path):
    db = str(tmp_path / "test.db")
    points.add(conn, person(conn, "gm"), "D1 +25 before backup", "points")
    storage.backup(db, str(tmp_path / "backup.db"))

    points.add(conn, person(conn, "gm"), "D1 +1000 after backup", "points")
    conn.close()
    storage.restore(str(tmp_path / "backup.db"), db)

    again = storage.connect(db)
    assert points.total(again, "D1", "points") == 25


def test_restore_refuses_bad_files(conn, tmp_path):
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"this is not a database" * 100)
    with pytest.raises(ValueError):
        storage.restore(str(junk), str(tmp_path / "test.db"))
    with pytest.raises(ValueError):
        storage.restore(str(tmp_path / "missing.db"), str(tmp_path / "test.db"))
    other = storage.sqlite3.connect(str(tmp_path / "other.db"))
    other.execute("CREATE TABLE notes (x)")
    other.close()
    with pytest.raises(ValueError, match="not an iconbot database"):
        storage.restore(str(tmp_path / "other.db"), str(tmp_path / "test.db"))
    # The live database is untouched.
    assert points.total(conn, "D1", "points") == 0
