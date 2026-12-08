from datetime import datetime
from pathlib import Path

from fsr_monitor.storage.naming import new_recording_paths, recording_stem

START = datetime(2026, 12, 3, 14, 5, 9)


def test_stem_has_no_colons() -> None:
    assert recording_stem(START) == "recording_2026-12-03_14-05-09"


def test_paths(tmp_path: Path) -> None:
    sqlite, xlsx = new_recording_paths(tmp_path, START)
    assert sqlite == tmp_path / "recording_2026-12-03_14-05-09.sqlite"
    assert xlsx == tmp_path / "recording_2026-12-03_14-05-09.xlsx"


def test_creates_missing_folder(tmp_path: Path) -> None:
    folder = tmp_path / "a" / "recordings"
    sqlite, _ = new_recording_paths(folder, START)
    assert folder.is_dir()
    assert sqlite.parent == folder


def test_never_overwrites_existing_recording(tmp_path: Path) -> None:
    first, _ = new_recording_paths(tmp_path, START)
    first.touch()
    second, second_xlsx = new_recording_paths(tmp_path, START)
    assert second.name == "recording_2026-12-03_14-05-09_2.sqlite"
    assert second_xlsx.name == "recording_2026-12-03_14-05-09_2.xlsx"
    second.touch()
    third, _ = new_recording_paths(tmp_path, START)
    assert third.name == "recording_2026-12-03_14-05-09_3.sqlite"


def test_existing_xlsx_alone_also_counts(tmp_path: Path) -> None:
    (tmp_path / "recording_2026-12-03_14-05-09.xlsx").touch()
    sqlite, _ = new_recording_paths(tmp_path, START)
    assert sqlite.name == "recording_2026-12-03_14-05-09_2.sqlite"
