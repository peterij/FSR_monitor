from functools import partial
from pathlib import Path

import pytest
from make_recording import make_recording

import fsr_monitor.export_cli as export_cli
from fsr_monitor.export_cli import main, plan_jobs
from fsr_monitor.storage.excel import export_to_excel


def test_plan_single_file(tmp_path: Path) -> None:
    sqlite = make_recording(tmp_path, n_samples=3)
    jobs, errors = plan_jobs([sqlite], overwrite=False)
    assert errors == []
    assert [(j.sqlite_path, j.xlsx_path, j.skip_reason) for j in jobs] == [
        (sqlite, sqlite.with_suffix(".xlsx"), None)
    ]


def test_plan_folder_skips_existing_xlsx_unless_overwrite(tmp_path: Path) -> None:
    a = make_recording(tmp_path, n_samples=3)
    b = tmp_path / "recording_b.sqlite"
    b.write_bytes(a.read_bytes())
    a.with_suffix(".xlsx").touch()

    jobs, _ = plan_jobs([tmp_path], overwrite=False)
    assert {j.sqlite_path.name: j.skip_reason is not None for j in jobs} == {
        a.name: True,
        b.name: False,
    }
    jobs, _ = plan_jobs([tmp_path], overwrite=True)
    assert all(j.skip_reason is None for j in jobs)


def test_plan_reports_missing_paths_and_empty_folders(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    jobs, errors = plan_jobs([tmp_path / "nope.sqlite", empty], overwrite=False)
    assert jobs == []
    assert len(errors) == 2
    assert "not found" in errors[0] and "no .sqlite files" in errors[1]


def test_main_exports_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sqlite = make_recording(tmp_path, n_samples=5)
    assert main([str(tmp_path)]) == 0
    assert sqlite.with_suffix(".xlsx").exists()
    assert "(5 rows, 1 data sheet)" in capsys.readouterr().out

    # Second run: nothing to do, still success.
    assert main([str(tmp_path)]) == 0
    assert "skipped" in capsys.readouterr().out


def test_main_continues_after_a_bad_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good = make_recording(tmp_path, n_samples=5)
    bad = tmp_path / "aaa_broken.sqlite"  # sorted first
    bad.write_bytes(b"garbage")
    assert main([str(tmp_path)]) == 1  # failure is reported in the exit code
    out = capsys.readouterr().out
    assert "aaa_broken.sqlite: exporting...\n  FAILED: not a recording" in out
    assert good.with_suffix(".xlsx").exists()  # the good file was still exported


def test_main_missing_path_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path / "nope.sqlite")]) == 1
    assert "not found" in capsys.readouterr().err


def test_long_recordings_one_row_per_second_unless_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Pretend "longer than one day" means "longer than 2 s" (the recording is 5 s).
    monkeypatch.setattr(
        export_cli, "export_to_excel", partial(export_to_excel, full_resolution_max_s=2.0)
    )
    sqlite = make_recording(tmp_path, n_samples=100)
    assert main([str(sqlite)]) == 0
    assert "(5 rows, 1 data sheet, one row per second)" in capsys.readouterr().out
    assert main([str(sqlite), "--overwrite", "--full"]) == 0
    assert "(100 rows, 1 data sheet)" in capsys.readouterr().out
