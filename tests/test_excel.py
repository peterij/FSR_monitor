"""Tests for the SQLite -> Excel conversion (storage/excel.py)."""

import math
from datetime import datetime
from pathlib import Path
from statistics import mean

import pytest
from make_recording import T0, make_recording, sample_values
from openpyxl import load_workbook

from fsr_monitor.storage import database
from fsr_monitor.storage.excel import (
    AVERAGES_HEADER,
    HEADER,
    data_sheet_names,
    export_to_excel,
    use_averages,
)


def sheet_rows(xlsx: Path, sheet: str) -> list[tuple[object, ...]]:
    wb = load_workbook(xlsx, read_only=True)
    try:
        return [tuple(r) for r in wb[sheet].iter_rows(values_only=True)]
    finally:
        wb.close()


def sheet_names(xlsx: Path) -> list[str]:
    wb = load_workbook(xlsx, read_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def metadata_sheet(xlsx: Path) -> dict[str, str]:
    return {str(r[0]): str(r[1]) for r in sheet_rows(xlsx, "Metadata")[1:]}


# --- the Excel file ---------------------------------------------------------------------


def test_header_rows_and_values(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=25)
    result = export_to_excel(sqlite)
    assert result.xlsx_path == sqlite.with_suffix(".xlsx")
    assert result.n_rows == 25 and result.n_data_sheets == 1

    rows = sheet_rows(result.xlsx_path, "Data")
    assert rows[0] == tuple(HEADER)
    assert rows[0][2:5] == ("Voltage (V)", "Resistance (Ω)", "Conductance (µS)")
    assert len(rows) == 1 + 25
    t, elapsed, voltage, resistance, conductance, counts, n_raw = rows[4]  # sample 3
    assert isinstance(t, datetime)
    expected_t = datetime.fromtimestamp(T0 + 3 / 20)
    assert abs((t - expected_t).total_seconds()) < 0.001
    assert elapsed == pytest.approx(0.15)
    c, n, v, r, g = sample_values(3)
    assert (voltage, resistance, conductance, counts, n_raw) == pytest.approx((v, r, g, c, n))


def test_unknown_resistance_is_an_empty_cell(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=12)
    rows = sheet_rows(export_to_excel(sqlite).xlsx_path, "Data")
    # Samples 0 and 10 are "not pressed": count 0, resistance unknown, conductance 0.
    for row in (rows[1], rows[11]):
        assert row[2:7] == (0.0, None, 0.0, 0.0, 50)
    assert rows[2][3] is not None


def test_metadata_and_events_sheets(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=10)
    xlsx = export_to_excel(sqlite).xlsx_path
    assert sheet_names(xlsx) == ["Data", "Metadata", "Events"]

    metadata = metadata_sheet(xlsx)
    assert metadata["sample_rate_hz"] == "20.0"
    assert metadata["start_t_unix"] == repr(T0)
    assert metadata["fixed_resistor_ohm"] == "10000.0"
    assert metadata["resistance_formula"].startswith("resistance_ohm = ")

    events = sheet_rows(xlsx, "Events")
    assert events[0] == ("Date-time (local)", "Elapsed (s)", "Message")
    messages = [r[2] for r in events[1:]]
    assert messages[0] == "recording started"
    assert "device reconnecting: no data" in messages
    assert messages[-1] == "recording stopped"


def test_split_over_sheets_with_small_row_limit(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=25)
    result = export_to_excel(sqlite, rows_per_sheet=10)
    assert result.n_data_sheets == 3
    assert sheet_names(result.xlsx_path) == ["Data", "Data 2", "Data 3", "Metadata", "Events"]
    counts = [len(sheet_rows(result.xlsx_path, s)) - 1 for s in ("Data", "Data 2", "Data 3")]
    assert counts == [10, 10, 5]
    # Every sheet has the header, and the data continues without gaps or overlap.
    assert sheet_rows(result.xlsx_path, "Data 2")[0] == tuple(HEADER)
    first_of_sheet_2 = sheet_rows(result.xlsx_path, "Data 2")[1]
    assert first_of_sheet_2[5] == pytest.approx(sample_values(10)[0])


def test_data_sheet_names() -> None:
    assert data_sheet_names(0, 10) == ["Data"]
    assert data_sheet_names(10, 10) == ["Data"]
    assert data_sheet_names(11, 10) == ["Data", "Data 2"]


def test_empty_recording_has_only_header(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=0)
    result = export_to_excel(sqlite)
    assert sheet_rows(result.xlsx_path, "Data") == [tuple(HEADER)]


def test_does_not_overwrite_unless_asked(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=5)
    xlsx = export_to_excel(sqlite).xlsx_path
    xlsx.write_bytes(b"edited by hand")
    with pytest.raises(FileExistsError):
        export_to_excel(sqlite)
    assert xlsx.read_bytes() == b"edited by hand"
    export_to_excel(sqlite, overwrite=True)
    assert len(sheet_rows(xlsx, "Data")) == 6


def test_not_a_recording_leaves_no_file(tmp_path: Path) -> None:
    bogus = tmp_path / "bogus.sqlite"
    bogus.write_bytes(b"this is not a database")
    with pytest.raises(ValueError, match="not a recording"):
        export_to_excel(bogus)
    other = tmp_path / "other.sqlite"
    conn = database.open_database(other)
    conn.execute("DROP TABLE events")
    conn.close()
    with pytest.raises(ValueError, match="events"):
        export_to_excel(other)
    assert not list(tmp_path.glob("*.xlsx"))


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        export_to_excel(tmp_path / "missing.sqlite")


def test_recording_left_open_after_crash_is_exported(tmp_path: Path) -> None:
    """Committed data that is still only in the -wal file is included."""
    path = tmp_path / "crashed.sqlite"
    conn = database.open_database(path)
    database.write_metadata(conn, {"start_t_unix": repr(T0)})
    database.insert_samples(conn, [(T0 + i, float(i), 1.0, 50, 0.0, 1e7, 0.1) for i in range(7)])
    conn.commit()  # committed, but never checkpointed or closed: "crash"
    try:
        result = export_to_excel(path)
    finally:
        conn.close()
    assert result.n_rows == 7
    assert len(sheet_rows(result.xlsx_path, "Data")) == 8


# --- one row per second for long recordings ---------------------------------------------------


def test_use_averages() -> None:
    day = 24 * 3600.0
    assert use_averages(day, None, day) is False  # exactly one day: every sample
    assert use_averages(day + 1, None, day) is True  # longer: one row per second
    assert use_averages(3 * day, True, day) is False  # --full
    assert use_averages(10.0, False, day) is True


def test_short_recording_has_every_sample(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=25)
    result = export_to_excel(sqlite)
    assert not result.averaged
    assert metadata_sheet(result.xlsx_path)["excel_data"] == "every sample"


def test_long_recording_gets_one_row_per_second(tmp_path: Path) -> None:
    # 100 samples at 20 Hz = 5 s; with a 2 s limit it counts as "long".
    sqlite = make_recording(tmp_path, n_samples=100)
    result = export_to_excel(sqlite, full_resolution_max_s=2.0)
    assert result.averaged and result.n_rows == 5

    rows = sheet_rows(result.xlsx_path, "Data")
    assert rows[0] == tuple(AVERAGES_HEADER)
    assert len(rows) == 1 + 5
    t, elapsed, v, v_min, v_max, g, g_min, g_max, counts, n = rows[1]  # second 0
    assert isinstance(t, datetime)
    assert abs((t - datetime.fromtimestamp(T0)).total_seconds()) < 0.001
    assert elapsed == 0
    second_0 = [sample_values(i) for i in range(20)]  # 20 samples at 20 Hz
    voltages = [x[2] for x in second_0]
    conductances = [x[4] for x in second_0]
    assert (v, v_min, v_max) == pytest.approx((mean(voltages), min(voltages), max(voltages)))
    assert (g, g_min, g_max) == pytest.approx(
        (mean(conductances), min(conductances), max(conductances))
    )
    assert counts == pytest.approx(mean(x[0] for x in second_0))
    assert n == 20
    assert [r[1] for r in rows[1:]] == [0, 1, 2, 3, 4]  # elapsed seconds


def test_averages_with_unknown_values(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite"
    conn = database.open_database(path)
    database.write_metadata(conn, {"start_t_unix": repr(T0)})
    nan = math.nan
    rows: list[database.SampleRow] = [
        (T0, 0.0, 1.0, 50, nan, nan, nan),  # second 0: nothing known
        (T0 + 1.0, 1.0, 1.0, 50, nan, nan, nan),  # second 1: one known value
        (T0 + 1.5, 1.5, 512.0, 50, 2.5, 1e4, 100.0),
    ]
    database.insert_samples(conn, rows)
    database.close_database(conn)
    data = sheet_rows(export_to_excel(path, full_resolution=False).xlsx_path, "Data")
    assert data[1][2:8] == (None,) * 6
    assert data[2][2:8] == (2.5, 2.5, 2.5, 100.0, 100.0, 100.0)  # NULL ignored, not 0
    assert data[2][9] == 2


def test_long_recording_keeps_every_sample_in_sqlite(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=100)
    xlsx = export_to_excel(sqlite, full_resolution_max_s=2.0).xlsx_path
    assert database.count_samples(sqlite) == 100  # the source is untouched
    note = metadata_sheet(xlsx)["excel_data"]
    assert note.startswith("one row per 1 s")
    assert sqlite.name in note
    assert sheet_rows(xlsx, "Metadata")[1][0] == "excel_data"  # first row, easy to see


def test_full_resolution_can_be_forced(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=100)
    result = export_to_excel(sqlite, full_resolution_max_s=2.0, full_resolution=True)
    assert not result.averaged
    assert len(sheet_rows(result.xlsx_path, "Data")) == 1 + 100


def test_averaged_rows_are_split_over_sheets_too(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=100)  # 5 one-second rows
    result = export_to_excel(sqlite, full_resolution_max_s=2.0, rows_per_sheet=2)
    assert result.n_data_sheets == 3
    counts = [len(sheet_rows(result.xlsx_path, s)) - 1 for s in ("Data", "Data 2", "Data 3")]
    assert counts == [2, 2, 1]
