"""Entry point of the app (`fsr-monitor`, `fsr-monitor-gui`).

Wires everything together: configuration, logging, the acquisition process (with
the real or fake device) and the GUI.
"""

import argparse
import functools
import logging
from collections.abc import Callable
from importlib.metadata import version

from fsr_monitor.app_logging import log_file_path, setup_logging
from fsr_monitor.config import APP_ID, Config
from fsr_monitor.devices.base import FsrDevice
from fsr_monitor.devices.fake import FakeFsrDevice
from fsr_monitor.gui.app import run_gui
from fsr_monitor.models import finished_recordings
from fsr_monitor.workers.acquisition_process import AcquisitionProcess
from fsr_monitor.workers.exporter import BackgroundExporter

log = logging.getLogger(__name__)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=APP_ID)
    parser.add_argument(
        "--fake", action="store_true", help="use the simulated device (no hardware)"
    )
    parser.add_argument(
        "--exit-after", type=float, default=None, metavar="SECONDS", help=argparse.SUPPRESS
    )
    args = parser.parse_args(argv)
    if not args.fake:
        parser.error("the real Arduino is not supported yet (step 8); use --fake")
    return args


def device_factory(config: Config, fake: bool) -> Callable[[], FsrDevice]:
    """A picklable function that creates the device inside the acquisition process."""
    if fake:
        return functools.partial(
            FakeFsrDevice, circuit=config.circuit, period_s=config.acquisition.period_s
        )
    raise NotImplementedError("the real Arduino device is added in step 8")


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    config = Config()
    setup_logging(config.data_dir)
    log.info(
        "%s %s starting (data folder %s, fake=%s)",
        APP_ID,
        version(APP_ID),
        config.data_dir.resolve(),
        args.fake,
    )

    acquisition = AcquisitionProcess(
        device_factory(config, args.fake),
        config.acquisition,
        config.circuit,
        config.data_dir,
        config.recording,
    )
    exporter = BackgroundExporter()
    acquisition.start()
    try:
        run_gui(config, acquisition.messages, acquisition, exporter, exit_after_s=args.exit_after)
    except Exception:
        log.exception("Unexpected error; see %s", log_file_path(config.data_dir))
        raise
    finally:
        # Also closes an active recording cleanly (inside the acquisition process).
        # Messages the GUI did not see any more may report a recording that just
        # ended: export it too, and wait for all exports before exiting.
        leftover = acquisition.stop()
        for sqlite_path in finished_recordings(leftover):
            exporter.submit(sqlite_path)
        if exporter.busy:
            log.info("Exporting the last recording to Excel, please wait...")
        exporter.shutdown()
        log.info("%s closed", APP_ID)
