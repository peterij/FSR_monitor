"""Run Excel exports in the background, one at a time, in a separate process.

Writing hours of data to Excel takes seconds of CPU time, which in a thread would
compete with the GUI for the GIL and make the window stutter. The conversion itself
is `storage/excel.py::export_to_excel`; the GUI polls `BackgroundExporter.latest()`
every frame and shows the returned `ExportStatus` (defined in models.py).
"""

from concurrent.futures import Executor, Future, ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

from fsr_monitor.models import ExportState, ExportStatus
from fsr_monitor.storage.excel import ExportResult, export_to_excel, xlsx_path_for


def _export_job(sqlite_path: Path) -> ExportResult:
    """Runs in the export process. Top-level, so it can be pickled."""
    return export_to_excel(sqlite_path, overwrite=True)


class BackgroundExporter:
    """Runs exports one at a time in a separate process; the GUI polls `latest()`."""

    def __init__(self, executor: Executor | None = None) -> None:
        """`executor`: tests pass a ThreadPoolExecutor; the app uses a process."""
        self._executor = executor or ProcessPoolExecutor(
            max_workers=1, mp_context=get_context("spawn")
        )
        self._jobs: list[tuple[Path, Future[ExportResult]]] = []

    def submit(self, sqlite_path: Path) -> None:
        self._jobs.append((sqlite_path, self._executor.submit(_export_job, sqlite_path)))

    def latest(self) -> ExportStatus | None:
        """Status of the most recently submitted export (None if there was none)."""
        if not self._jobs:
            return None
        sqlite_path, future = self._jobs[-1]
        xlsx = xlsx_path_for(sqlite_path)
        if not future.done():
            return ExportStatus(ExportState.RUNNING, sqlite_path, xlsx)
        error = future.exception()
        if error is not None:
            return ExportStatus(ExportState.FAILED, sqlite_path, xlsx, str(error) or repr(error))
        result = future.result()
        return ExportStatus(
            ExportState.DONE, sqlite_path, result.xlsx_path, averaged=result.averaged
        )

    @property
    def busy(self) -> bool:
        return any(not f.done() for _, f in self._jobs)

    def shutdown(self) -> None:
        """Wait for all submitted exports to finish."""
        self._executor.shutdown(wait=True)
