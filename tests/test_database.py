import math
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from fsr_monitor.storage import database

ROWS: list[database.SampleRow] = [
    (1000.0 + i * 0.05, i * 0.05, 100.0 + i, 50, 0.5 + i * 0.01, 1e4 + i, 100.0 - i)
    for i in range(100)
]


def test_wal_mode_is_active(tmp_path: Path) -> None:
    conn = database.open_database(tmp_path / "r.sqlite")
    assert database.journal_mode(conn) == "wal"
    conn.close()


def test_batched_inserts_read_back(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite"
    conn = database.open_database(path)
    database.insert_samples(conn, ROWS[:60])
    conn.commit()
    database.insert_samples(conn, ROWS[60:])
    database.close_database(conn)
    assert database.read_samples(path) == ROWS
    assert database.count_samples(path) == 100


def test_nan_is_stored_as_null_and_read_as_nan(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite"
    conn = database.open_database(path)
    database.insert_samples(conn, [(1000.0, 0.0, 0.0, 50, 0.0, math.nan, 0.0)])
    database.insert_samples(conn, [(1000.05, 0.05, 1.0, 50, math.nan, math.nan, math.nan)])
    database.close_database(conn)
    with closing(sqlite3.connect(path)) as c:
        rows = c.execute("SELECT voltage_v, resistance_ohm, conductance_us FROM samples")
        assert rows.fetchall() == [(0.0, None, 0.0), (None, None, None)]
    first, second = database.read_samples(path)
    assert first[:5] == (1000.0, 0.0, 0.0, 50, 0.0)
    assert math.isnan(first[5]) and first[6] == 0.0
    assert all(math.isnan(v) for v in second[4:])


def test_metadata_and_events(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite"
    conn = database.open_database(path)
    database.write_metadata(conn, {"sample_rate_hz": "20.0", "zero_pa_at_start": "none"})
    database.write_metadata(conn, {"sample_rate_hz": "50.0"})  # replace a key
    database.insert_event(conn, 1000.0, "recording started")
    database.insert_event(conn, 1001.5, "device reconnecting")
    database.close_database(conn)
    assert database.read_metadata(path) == {"sample_rate_hz": "50.0", "zero_pa_at_start": "none"}
    assert database.read_events(path) == [
        (1000.0, "recording started"),
        (1001.5, "device reconnecting"),
    ]


def test_close_leaves_a_self_contained_file(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite"
    conn = database.open_database(path)
    database.insert_samples(conn, ROWS)
    database.close_database(conn)
    wal = tmp_path / "r.sqlite-wal"
    # After the TRUNCATE checkpoint the WAL file is gone or empty.
    assert not wal.exists() or wal.stat().st_size == 0


def test_committed_data_survives_without_close(tmp_path: Path) -> None:
    """Simulates a crash: committed rows are readable even if close() never ran."""
    path = tmp_path / "r.sqlite"
    conn = database.open_database(path)
    database.insert_samples(conn, ROWS[:10])
    conn.commit()
    database.insert_samples(conn, ROWS[10:20])  # not committed
    assert database.read_samples(path) == ROWS[:10]
    conn.close()


def test_delete_samples_from(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite"
    conn = database.open_database(path)
    database.insert_samples(conn, ROWS[:10])
    assert database.delete_samples_from(conn, ROWS[7][0]) == 3
    database.close_database(conn)
    assert database.read_samples(path) == ROWS[:7]


def test_reading_a_missing_file_does_not_create_it(tmp_path: Path) -> None:
    path = tmp_path / "missing.sqlite"
    with pytest.raises(FileNotFoundError):
        database.read_samples(path)
    assert not path.exists()


def test_check_is_recording(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite"
    database.close_database(database.open_database(path))
    database.check_is_recording(path)  # no error
    other = tmp_path / "other.sqlite"
    with closing(sqlite3.connect(other)) as c:
        c.execute("CREATE TABLE x (a)")
    with pytest.raises(ValueError, match="missing table"):
        database.check_is_recording(other)
    text = tmp_path / "text.sqlite"
    text.write_text("not a database at all, just some text that is long enough" * 20)
    with pytest.raises(ValueError, match="not a recording"):
        database.check_is_recording(text)
