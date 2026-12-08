"""Logging for every process of the app: a log file in the data folder, plus the
terminal when there is one (under `pythonw`, `fsr-monitor-gui.exe`, there is none).
"""

import logging
import sys
from pathlib import Path

from fsr_monitor.config import APP_ID

FORMAT = "%(asctime)s %(processName)s %(levelname)s %(name)s: %(message)s"


def log_file_path(data_dir: Path) -> Path:
    return data_dir / f"{APP_ID}.log"


def setup_logging(data_dir: Path, level: int = logging.INFO) -> None:
    """Configure the root logger. A log file that cannot be written never stops the app."""
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):  # setting up twice must not duplicate lines
        root.removeHandler(handler)
        handler.close()
    formatter = logging.Formatter(FORMAT)

    if sys.stderr is not None:  # None under pythonw
        terminal = logging.StreamHandler(sys.stderr)
        terminal.setFormatter(formatter)
        root.addHandler(terminal)

    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        file = logging.FileHandler(log_file_path(data_dir), mode="a", encoding="utf-8")
    except OSError as error:
        logging.getLogger(__name__).warning("No log file (%s); logging to terminal only", error)
        return
    file.setFormatter(formatter)
    root.addHandler(file)
