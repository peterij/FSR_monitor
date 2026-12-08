"""Convert a recording (SQLite) to an Excel file (.xlsx).

`export_to_excel()` is the single function that writes Excel files. It is used by

- the automatic export after a recording stops (`workers/exporter.py` runs it in a
  separate process), and
- the `fsr-monitor-export` command (`export_cli.py`).

Excel layout:

- "Data" sheet(s): local date-time, elapsed seconds, voltage, resistance,
  conductance, raw ADC count, raw readings per sample. Excel allows 1,048,576 rows
  per sheet (14.5 h at 20 Hz); longer recordings continue on "Data 2", "Data 3", ...
  Recordings longer than one day get **one row per second** instead (mean / min /
  max of voltage and conductance, mean ADC count, number of samples), so the file
  stays workable in Excel. All samples always remain in the .sqlite file.
- "Metadata" sheet: key / value (start time, circuit, formulas, ...).
- "Events" sheet: local date-time, elapsed seconds, message (markers, device).

The resistance is empty (not 0) where it is unknown (FSR not pressed: count 0).
"""

import math
import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import Cell

from fsr_monitor.storage import database

EXCEL_MAX_ROWS = 1_048_576
MAX_DATA_ROWS_PER_SHEET = EXCEL_MAX_ROWS - 1  # one row for the header
DATETIME_FORMAT = "yyyy-mm-dd hh:mm:ss.000"
ELAPSED_FORMAT = "0.000"
SECONDS_FORMAT = "0"
VOLTAGE_FORMAT = "0.0000"  # 0.1 mV (one ADC step is 4.9 mV; means are finer)
RESISTANCE_FORMAT = "0"  # 1 Ohm
CONDUCTANCE_FORMAT = "0.000"  # 1 nS
COUNTS_FORMAT = "0.00"

FULL_RESOLUTION_MAX_S = 24 * 3600.0
"""Recordings up to this duration are exported with every sample (experiments last
3 h = 216,000 rows in Baro Pressure). Longer ones get one row per `AVERAGE_INTERVAL_S`."""
AVERAGE_INTERVAL_S = 1.0

HEADER = [
    "Date-time (local)",
    "Elapsed (s)",
    "Voltage (V)",
    "Resistance (Ω)",
    "Conductance (µS)",
    "ADC (counts)",
    "Raw readings",
]
AVERAGES_HEADER = [
    "Date-time (local)",
    "Elapsed (s)",
    "Voltage mean (V)",
    "Voltage min (V)",
    "Voltage max (V)",
    "Conductance mean (µS)",
    "Conductance min (µS)",
    "Conductance max (µS)",
    "ADC mean (counts)",
    "Samples",
]


@dataclass(frozen=True)
class ExportResult:
    xlsx_path: Path
    n_rows: int  # data rows in the Excel file (samples, or intervals when averaged)
    n_data_sheets: int
    averaged: bool = False


def xlsx_path_for(sqlite_path: Path) -> Path:
    return sqlite_path.with_suffix(".xlsx")


def data_sheet_names(n_rows: int, rows_per_sheet: int) -> list[str]:
    """`["Data"]`, or `["Data", "Data 2", ...]` when the rows do not fit one sheet."""
    n_sheets = max(1, -(-n_rows // rows_per_sheet))
    return ["Data"] + [f"Data {i}" for i in range(2, n_sheets + 1)]


def use_averages(duration_s: float, full_resolution: bool | None, full_max_s: float) -> bool:
    """One row per interval instead of every sample?

    `full_resolution`: True / False forces the choice (`--full` on the command line);
    None decides by duration: averages for recordings longer than `full_max_s`.
    """
    if full_resolution is not None:
        return not full_resolution
    return duration_s > full_max_s


def averages_note(interval_s: float, sqlite_name: str) -> str:
    return (
        f"one row per {interval_s:g} s: mean, min and max of voltage and conductance, "
        f"mean ADC count, number of samples; every sample is in {sqlite_name}"
    )


def number_or_empty(value: float | None) -> float | None:
    """NaN / NULL become an empty cell (Excel has no NaN)."""
    return None if value is None or math.isnan(value) else value


def export_to_excel(
    sqlite_path: Path,
    xlsx_path: Path | None = None,
    *,
    rows_per_sheet: int = MAX_DATA_ROWS_PER_SHEET,
    overwrite: bool = False,
    full_resolution: bool | None = None,
    full_resolution_max_s: float = FULL_RESOLUTION_MAX_S,
    average_interval_s: float = AVERAGE_INTERVAL_S,
) -> ExportResult:
    """Write the recording at `sqlite_path` to an Excel file.

    `xlsx_path` defaults to the same name with `.xlsx`. `rows_per_sheet` is the
    maximum number of data rows per sheet (tests use a small value). An existing file
    is only replaced when `overwrite` is True. The file is first written under a
    temporary name and then renamed, so there is never a half-written `.xlsx`.

    Recordings longer than `full_resolution_max_s` get one row per
    `average_interval_s` (see `use_averages`); `full_resolution` overrides that.

    Raises FileNotFoundError, FileExistsError, ValueError (not a recording), or
    OSError / sqlite3.Error on I/O problems.
    """
    if rows_per_sheet < 1:
        raise ValueError("rows_per_sheet must be >= 1")
    if xlsx_path is None:
        xlsx_path = xlsx_path_for(sqlite_path)
    if xlsx_path.exists() and not overwrite:
        raise FileExistsError(f"{xlsx_path.name} already exists")
    database.check_is_recording(sqlite_path)

    metadata = database.read_metadata(sqlite_path)
    events = database.read_events(sqlite_path)
    start_t = float(metadata.get("start_t_unix", "nan"))
    averaged = use_averages(
        database.recording_duration_s(sqlite_path), full_resolution, full_resolution_max_s
    )

    wb = Workbook(write_only=True)
    if averaged:
        n_rows = database.count_intervals(sqlite_path, average_interval_s)
        header = AVERAGES_HEADER
        excel_data = averages_note(average_interval_s, sqlite_path.name)
    else:
        n_rows = database.count_samples(sqlite_path)
        header = HEADER
        excel_data = "every sample"
    sheet_names = data_sheet_names(n_rows, rows_per_sheet)
    sheets = [_Sheet(wb, name) for name in sheet_names]
    for ws in sheets:
        _setup_data_sheet(ws, header)
    if averaged:
        rows = database.iter_interval_stats(sqlite_path, average_interval_s)
        _write_intervals(sheets, rows, rows_per_sheet, start_t, average_interval_s)
    else:
        _write_samples(sheets, database.iter_samples(sqlite_path), rows_per_sheet)
    _write_metadata(
        _Sheet(wb, "Metadata"), {"excel_data": excel_data, **dict(sorted(metadata.items()))}
    )
    _write_events(_Sheet(wb, "Events"), events, start_t)

    tmp_path = xlsx_path.with_name(xlsx_path.stem + ".partial.xlsx")
    try:
        wb.save(tmp_path)
        os.replace(tmp_path, xlsx_path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return ExportResult(xlsx_path, n_rows, len(sheet_names), averaged)


class _Sheet:
    """A write-only worksheet with just the operations we need.

    openpyxl attaches `append` and `column_dimensions` to write-only sheets at
    runtime, so its type stubs do not know them. This wrapper is the only place that
    uses them (through an explicitly `Any`-typed attribute); everything else stays
    fully typed.
    """

    def __init__(self, wb: Workbook, title: str) -> None:
        self._ws: Any = wb.create_sheet(title)

    def cell(self, value: str | float | datetime | None, number_format: str) -> Cell:
        c = WriteOnlyCell(self._ws, value=value)
        c.number_format = number_format
        return c

    def append(self, row: list[Cell | str | float | None]) -> None:
        self._ws.append(row)

    def set_widths(self, widths: dict[str, float]) -> None:
        for column, width in widths.items():
            self._ws.column_dimensions[column].width = width

    def freeze_header(self) -> None:
        self._ws.freeze_panes = "A2"


def _setup_data_sheet(ws: _Sheet, header: list[str]) -> None:
    ws.freeze_header()
    widths = {"A": 24.0, "B": 12.0}
    widths.update({col: 20.0 for col in "CDEFGHIJ"[: len(header) - 2]})
    ws.set_widths(widths)
    ws.append(list(header))


def _write_samples(
    sheets: list[_Sheet], rows: Iterable[database.SampleRow], rows_per_sheet: int
) -> None:
    # In write-only mode a number format needs a cell object per value.
    for i, (t_unix, t_elapsed, counts, n_raw, voltage, resistance, conductance) in enumerate(rows):
        ws = sheets[i // rows_per_sheet]
        ws.append(
            [
                ws.cell(datetime.fromtimestamp(t_unix), DATETIME_FORMAT),
                ws.cell(t_elapsed, ELAPSED_FORMAT),
                ws.cell(number_or_empty(voltage), VOLTAGE_FORMAT),
                ws.cell(number_or_empty(resistance), RESISTANCE_FORMAT),
                ws.cell(number_or_empty(conductance), CONDUCTANCE_FORMAT),
                ws.cell(counts, COUNTS_FORMAT),
                n_raw,
            ]
        )


def _write_intervals(
    sheets: list[_Sheet],
    rows: Iterable[database.IntervalRow],
    rows_per_sheet: int,
    start_t: float,
    interval_s: float,
) -> None:
    """One row per interval; the date-time and elapsed time are the interval start."""
    for i, (k, v, v_min, v_max, g, g_min, g_max, counts, n) in enumerate(rows):
        ws = sheets[i // rows_per_sheet]
        elapsed = k * interval_s
        ws.append(
            [
                ws.cell(datetime.fromtimestamp(start_t + elapsed), DATETIME_FORMAT),
                ws.cell(elapsed, SECONDS_FORMAT if interval_s >= 1 else ELAPSED_FORMAT),
                ws.cell(number_or_empty(v), VOLTAGE_FORMAT),
                ws.cell(number_or_empty(v_min), VOLTAGE_FORMAT),
                ws.cell(number_or_empty(v_max), VOLTAGE_FORMAT),
                ws.cell(number_or_empty(g), CONDUCTANCE_FORMAT),
                ws.cell(number_or_empty(g_min), CONDUCTANCE_FORMAT),
                ws.cell(number_or_empty(g_max), CONDUCTANCE_FORMAT),
                ws.cell(counts, COUNTS_FORMAT),
                n,
            ]
        )


def _write_metadata(ws: _Sheet, metadata: dict[str, str]) -> None:
    ws.set_widths({"A": 24, "B": 60})
    ws.append(["Key", "Value"])
    for key, value in metadata.items():  # in the given order ("excel_data" first)
        ws.append([key, value])


def _write_events(ws: _Sheet, events: list[tuple[float, str]], start_t: float) -> None:
    ws.set_widths({"A": 24, "B": 12, "C": 50})
    ws.append(["Date-time (local)", "Elapsed (s)", "Message"])
    for t_unix, message in events:
        ws.append(
            [
                ws.cell(datetime.fromtimestamp(t_unix), DATETIME_FORMAT),
                round(t_unix - start_t, 3),
                message,
            ]
        )
