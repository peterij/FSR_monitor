"""Tests for running exports in the background (workers/exporter.py)."""

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from make_recording import make_recording
from openpyxl import load_workbook

from fsr_monitor.models import ExportState
from fsr_monitor.workers.exporter import BackgroundExporter


def data_row_count(xlsx: Path) -> int:
    wb = load_workbook(xlsx, read_only=True)
    try:
        # Count rows: write-only files have no stored dimensions, so max_row is unknown.
        return sum(1 for _ in wb["Data"].iter_rows(values_only=True))
    finally:
        wb.close()


def wait_until_done(exporter: BackgroundExporter, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while exporter.busy and time.monotonic() < deadline:
        time.sleep(0.05)


def test_background_exporter_reports_status(tmp_path: Path) -> None:
    exporter = BackgroundExporter(ThreadPoolExecutor(max_workers=1))
    assert exporter.latest() is None
    sqlite = make_recording(tmp_path, n_samples=10)
    exporter.submit(sqlite)
    wait_until_done(exporter)
    status = exporter.latest()
    assert status is not None and status.state == ExportState.DONE
    assert status.xlsx_path == sqlite.with_suffix(".xlsx")
    assert status.xlsx_path.exists()

    exporter.submit(tmp_path / "missing.sqlite")
    wait_until_done(exporter)
    failed = exporter.latest()
    assert failed is not None and failed.state == ExportState.FAILED
    assert failed.error is not None and "missing.sqlite" in failed.error
    exporter.shutdown()


def test_background_exporter_in_a_real_process(tmp_path: Path) -> None:
    """The app's default: a separate process (checks that the job can be pickled)."""
    exporter = BackgroundExporter()
    sqlite = make_recording(tmp_path, n_samples=10)
    exporter.submit(sqlite)
    exporter.shutdown()  # waits
    status = exporter.latest()
    assert status is not None and status.state == ExportState.DONE
    assert data_row_count(status.xlsx_path) == 11
