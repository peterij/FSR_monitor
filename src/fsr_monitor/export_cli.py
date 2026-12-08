"""`fsr-monitor-export`: export existing recordings (.sqlite) to Excel.

Examples (PowerShell does not expand `*`, so pass a folder):

    uv run fsr-monitor-export recordings\\recording_2026-12-03_14-05-09.sqlite
    uv run fsr-monitor-export recordings              (every .sqlite without .xlsx)
    uv run fsr-monitor-export recordings --overwrite  (also replace existing .xlsx)
    uv run fsr-monitor-export recording.sqlite --full (every sample, also > 1 day)

Uses the same `export_to_excel()` as the automatic export after a recording, so the
Excel files look the same either way. Useful after a crash: committed data that is
still in the `-wal` file next to the database is included automatically.
"""

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from fsr_monitor.storage.excel import export_to_excel, xlsx_path_for


@dataclass(frozen=True)
class Job:
    sqlite_path: Path
    xlsx_path: Path
    skip_reason: str | None = None


def plan_jobs(paths: list[Path], overwrite: bool) -> tuple[list[Job], list[str]]:
    """Decide what to export. Returns (jobs, errors for paths that do not exist).

    A folder means: every `*.sqlite` directly in it. A file is exported as given.
    An existing `.xlsx` is skipped unless `overwrite` is True: it may contain
    manual edits.
    """
    jobs: list[Job] = []
    errors: list[str] = []
    for path in paths:
        if path.is_dir():
            files = sorted(path.glob("*.sqlite"))
            if not files:
                errors.append(f"{path}: no .sqlite files in this folder")
        elif path.is_file():
            files = [path]
        else:
            errors.append(f"{path}: file or folder not found")
            continue
        for f in files:
            xlsx = xlsx_path_for(f)
            skip = None
            if xlsx.exists() and not overwrite:
                skip = ".xlsx already exists (use --overwrite)"
            jobs.append(Job(f, xlsx, skip))
    return jobs, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fsr-monitor-export",
        description="Export FSR Monitor recordings (.sqlite) to Excel (.xlsx).",
    )
    parser.add_argument(
        "paths",
        nargs="+",
        type=Path,
        help=".sqlite file(s) and/or folder(s); a folder exports every .sqlite in it",
    )
    parser.add_argument("--overwrite", action="store_true", help="replace existing .xlsx files")
    parser.add_argument(
        "--full",
        action="store_true",
        help="every sample, also for recordings longer than one day "
        "(default for those: one row per second)",
    )
    args = parser.parse_args(argv)
    paths: list[Path] = args.paths
    overwrite: bool = args.overwrite
    full: bool = args.full

    jobs, errors = plan_jobs(paths, overwrite)
    for error in errors:
        print(f"error: {error}", file=sys.stderr)

    failed = bool(errors)
    for job in jobs:
        name = job.sqlite_path.name
        if job.skip_reason is not None:
            print(f"{name}: skipped, {job.skip_reason}")
            continue
        print(f"{name}: exporting...", flush=True)
        try:
            result = export_to_excel(
                job.sqlite_path,
                job.xlsx_path,
                overwrite=overwrite,
                full_resolution=True if full else None,
            )
        except (OSError, sqlite3.Error, ValueError) as e:
            print(f"  FAILED: {e}")
            failed = True
            continue
        sheets = "sheet" if result.n_data_sheets == 1 else "sheets"
        kind = ", one row per second" if result.averaged else ""
        print(
            f"  saved {result.xlsx_path.name} "
            f"({result.n_rows} rows, {result.n_data_sheets} data {sheets}{kind})"
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
