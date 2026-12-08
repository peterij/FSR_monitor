"""Runs the AcquisitionWorker in a separate (child) process.

Why a process and not a thread: while the user drags or resizes the window, Windows
runs a loop inside the GUI thread that holds Python's GIL, which freezes every other
thread of the GUI process (measured in Pressure Monitor: a 3 s drag gave a 3 s gap).
A child process has its own GIL; its messages wait in a multiprocessing queue until
the GUI reads them.

The device is created *inside* the child by a picklable factory. The child stops
when its stop event is set or when the parent process has died, so it never keeps
the device open on its own.

The recorder runs as a second thread in the child: recording continues while the GUI
is blocked. Every worker message goes to the GUI and to the recorder (`Tee`). On
stop: the acquisition loop ends first, then the recorder handles what is left in its
inbox and closes an active recording, then the process exits.
"""

import logging
import multiprocessing as mp
import multiprocessing.queues as mpq
import multiprocessing.synchronize as mps
import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path

from fsr_monitor.app_logging import setup_logging
from fsr_monitor.config import AcquisitionSettings, FsrCircuit, RecordingSettings
from fsr_monitor.devices.base import FsrDevice
from fsr_monitor.keep_awake import SleepBlocker
from fsr_monitor.models import (
    AppMessage,
    PlaceMarker,
    RecordingCommand,
    StartRecording,
    StopRecording,
    WorkerMessage,
)
from fsr_monitor.workers.acquisition import AcquisitionWorker, MessageSink, StopSignal
from fsr_monitor.workers.recorder import Recorder, run_recorder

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


class Tee:
    """A message sink that puts every message into several queues."""

    def __init__(self, *sinks: MessageSink) -> None:
        self._sinks = sinks

    def put(self, item: WorkerMessage, /) -> None:
        for sink in self._sinks:
            sink.put(item)


def _child_main(
    device_factory: Callable[[], FsrDevice],
    settings: AcquisitionSettings,
    circuit: FsrCircuit,
    recording: RecordingSettings,
    messages: "mpq.Queue[AppMessage]",
    recording_commands: "mpq.Queue[RecordingCommand]",
    stop_event: mps.Event,
    data_dir: Path,
) -> None:
    setup_logging(data_dir)
    log.info("Acquisition process started")
    inbox: queue.Queue[WorkerMessage] = queue.Queue()
    recorder = Recorder(data_dir, recording, settings.sample_rate_hz, circuit, messages.put)
    recorder_stop = threading.Event()
    recorder_thread = threading.Thread(
        target=run_recorder,
        args=(recorder, inbox, recording_commands, recorder_stop, SleepBlocker().set_blocked),
        name="recorder",
    )
    recorder_thread.start()
    try:
        worker = AcquisitionWorker(device_factory(), settings, circuit, Tee(messages, inbox))
        worker.run(StopOrOrphaned(stop_event, _parent_alive))
    except Exception:
        log.exception("Acquisition process failed")
        raise
    finally:
        # The recorder handles its remaining inbox and closes an active recording.
        recorder_stop.set()
        recorder_thread.join()
        log.info("Acquisition process stopped")


class AcquisitionProcess:
    """GUI side: start the child, send commands, read messages, stop it."""

    def __init__(
        self,
        device_factory: Callable[[], FsrDevice],
        settings: AcquisitionSettings,
        circuit: FsrCircuit,
        data_dir: Path,
        recording: RecordingSettings | None = None,
    ) -> None:
        context = mp.get_context("spawn")
        self.messages: mpq.Queue[AppMessage] = context.Queue()
        self.recording_commands: mpq.Queue[RecordingCommand] = context.Queue()
        self._stop_event = context.Event()
        self._process = context.Process(
            target=_child_main,
            args=(
                device_factory,
                settings,
                circuit,
                recording if recording is not None else RecordingSettings(),
                self.messages,
                self.recording_commands,
                self._stop_event,
                data_dir,
            ),
            name="acquisition",
        )

    @property
    def pid(self) -> int | None:
        return self._process.pid

    def start(self) -> None:
        self._process.start()

    def is_alive(self) -> bool:
        return self._process.is_alive()

    # Commands from the GUI (the gui.app.Control protocol)

    def start_recording(self, t: float) -> None:
        """Record the samples taken from `t` (the moment of the click) on."""
        self.recording_commands.put(StartRecording(t))

    def stop_recording(self, t: float) -> None:
        """Record the samples taken before `t` (the moment of the click), then close."""
        self.recording_commands.put(StopRecording(t))

    def place_marker(self, t: float, number: int) -> None:
        """Note "marker <number>" at `t` in the current recording."""
        self.recording_commands.put(PlaceMarker(t, number))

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
