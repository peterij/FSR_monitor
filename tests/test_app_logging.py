import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from fsr_monitor.app_logging import log_file_path, setup_logging


@pytest.fixture(autouse=True)
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)


def test_log_file_is_written_and_appended(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    logging.getLogger("test").info("first")
    setup_logging(tmp_path)  # second start of the app
    logging.getLogger("test").info("second")
    text = log_file_path(tmp_path).read_text(encoding="utf-8")
    assert "first" in text
    assert "second" in text
    assert text.count("second") == 1  # no duplicate handlers


def test_no_terminal_handler_under_pythonw(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stderr", None)
    setup_logging(tmp_path)
    handlers = logging.getLogger().handlers
    assert [type(h) for h in handlers] == [logging.FileHandler]


def test_unwritable_log_file_does_not_stop_the_app(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    setup_logging(blocker / "data")  # cannot create a folder inside a file
    logging.getLogger("test").info("still works")
    assert all(not isinstance(h, logging.FileHandler) for h in logging.getLogger().handlers)
