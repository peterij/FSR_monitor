"""File names for recordings, based on the local start time.

Example: `recordings/recording_2026-12-03_14-05-09.sqlite` and the same stem with
`.xlsx`. No colons in the time: they are not allowed in Windows file names.
"""

from datetime import datetime
from pathlib import Path

STEM_FORMAT = "recording_%Y-%m-%d_%H-%M-%S"


def recording_stem(start: datetime) -> str:
    return start.strftime(STEM_FORMAT)


def new_recording_paths(folder: Path, start: datetime) -> tuple[Path, Path]:
    """(sqlite path, xlsx path) for a recording that starts at `start` (local time).

    Creates `folder` if needed. If a recording with the same name already exists
    (two starts within one second), `_2`, `_3`, ... is appended, so an existing
    file is never overwritten.
    """
    folder.mkdir(parents=True, exist_ok=True)
    stem = recording_stem(start)
    candidate = stem
    n = 1
    while (folder / f"{candidate}.sqlite").exists() or (folder / f"{candidate}.xlsx").exists():
        n += 1
        candidate = f"{stem}_{n}"
    return folder / f"{candidate}.sqlite", folder / f"{candidate}.xlsx"
