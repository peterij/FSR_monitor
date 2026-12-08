"""Runs the AcquisitionWorker in a separate (child) process.

Why a process and not a thread: while the user drags or resizes the window, Windows
runs a loop inside the GUI thread that holds Python's GIL, which freezes every other
thread of the GUI process (measured in Pressure Monitor: a 3 s drag gave a 3 s gap).
A child process has its own GIL; its messages wait in a multiprocessing queue until
the GUI reads them.

The device is created *inside* the child by a picklable factory. The child stops
when its stop event is set or when the parent process has died, so it never keeps
the device open on its own.

The recorder (a second thread in the child) is added in step 6.
"""

import logging
import multiprocessing as mp
import multiprocessing.queues as mpq
import multiprocessing.synchronize as mps
import queue
import time
from collections.abc import Callable
from pathlib import Path

from fsr_monitor.app_logging import setup_logging
from fsr_monitor.config import AcquisitionSettings, FsrCircuit
from fsr_monitor.devices.base import FsrDevice
from fsr_monitor.models import AppMessage
from fsr_monitor.workers.acquisition import AcquisitionWorker, StopSignal

log = logging.getLogger(__name__)

PARENT_CHECK_S = 0.5  # how often a waiting child checks that its parent is alive


class StopOrOrphaned:
    """Stop signal for the child: set by the parent, or the parent is gone."""

    def __init__(self, event: StopSignal, parent_alive: Callable[[], bool]) -> None:
        self._event = event
        self._parent_alive = parent_alive

    def is_set(self) -> bool:
        return self._event.is_set() or not self._parent_alive()

    def wait(self, timeout: float | None = None) -> bool:
        end = None if timeout is None else time.perf_counter() + timeout
        while True:
            if self.is_set():
                return True
            remaining = PARENT_CHECK_S if end is None else end - time.perf_counter()
            if remaining <= 0:
                return False
            self._event.wait(min(remaining, PARENT_CHECK_S))


def _parent_alive() -> bool:
    parent = mp.parent_process()
    return parent is None or parent.is_alive()


def _child_main(
    device_factory: Callable[[], FsrDevice],
    settings: AcquisitionSettings,
    circuit: FsrCircuit,
    messages: "mpq.Queue[AppMessage]",
    stop_event: mps.Event,
    data_dir: Path,
) -> None:
    setup_logging(data_dir)
    log.info("Acquisition process started")
    try:
        worker = AcquisitionWorker(device_factory(), settings, circuit, messages)
        worker.run(StopOrOrphaned(stop_event, _parent_alive))
    except Exception:
        log.exception("Acquisition process failed")
        raise
    finally:
        log.info("Acquisition process stopped")


class AcquisitionProcess:
    """GUI side: start the child, read messages, stop it."""

    def __init__(
        self,
        device_factory: Callable[[], FsrDevice],
        settings: AcquisitionSettings,
        circuit: FsrCircuit,
        data_dir: Path,
    ) -> None:
        context = mp.get_context("spawn")
        self.messages: mpq.Queue[AppMessage] = context.Queue()
        self._stop_event = context.Event()
        self._process = context.Process(
            target=_child_main,
            args=(device_factory, settings, circuit, self.messages, self._stop_event, data_dir),
            name="acquisition",
        )

    @property
    def pid(self) -> int | None:
        return self._process.pid

    def start(self) -> None:
        self._process.start()

    def is_alive(self) -> bool:
        return self._process.is_alive()

    def stop(self, timeout_s: float = 5.0) -> list[AppMessage]:
        """Stop the child and return the messages it still sent.

        The queue is drained while waiting: a child does not exit until the data it
        put in a queue has been read. Terminate only as a last resort.
        """
        self._stop_event.set()
        left: list[AppMessage] = []
        end = time.perf_counter() + timeout_s
        while self._process.is_alive() and time.perf_counter() < end:
            left.extend(_drain(self.messages, wait_s=0.05))
        if self._process.is_alive():
            log.warning("Acquisition process did not stop in %.0f s; terminating", timeout_s)
            self._process.terminate()
        self._process.join(timeout=2.0)
        left.extend(_drain(self.messages, wait_s=0.0))
        return left


def _drain(source: "mpq.Queue[AppMessage]", wait_s: float) -> list[AppMessage]:
    result: list[AppMessage] = []
    try:
        result.append(source.get(timeout=wait_s) if wait_s > 0 else source.get_nowait())
        while True:
            result.append(source.get_nowait())
    except queue.Empty:
        pass
    return result
