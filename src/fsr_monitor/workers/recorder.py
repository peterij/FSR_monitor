"""Recorder: writes samples to a SQLite database while recording.

It runs as a thread **inside the acquisition process** (see acquisition_process.py),
so it keeps writing while the GUI is blocked (e.g. while the window is dragged), and
a slow disk never delays a measurement.

Two parts:

- `Recorder`: the logic (start, handle a message, write a batch, stop). No threads;
  tests drive it directly with fake clocks and a temporary folder.
- `run_recorder()`: the thread loop that feeds a Recorder from queues.

The recorder receives *every* message from the acquisition worker. Samples are only
kept while recording (plus a few seconds while idle, see `idle_buffer_s`); the device
status is tracked all the time, so it is known at the start of a recording, and
changes during a recording are logged as events.
"""

import logging
import math
import queue
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from importlib import metadata
from pathlib import Path
from typing import Protocol

from fsr_monitor.config import APP_ID, FsrCircuit, RecordingSettings
from fsr_monitor.models import (
    DeviceStatus,
    PlaceMarker,
    RecorderStatus,
    RecordingCommand,
    RecordingState,
    Sample,
    StartRecording,
    StatusChanged,
    StopRecording,
    WorkerMessage,
    marker_text,
)
from fsr_monitor.storage import database
from fsr_monitor.storage.naming import new_recording_paths

log = logging.getLogger(__name__)

POLL_INTERVAL_S = 0.1  # the thread waits at most this long for a message


def app_version() -> str:
    try:
        return metadata.version(APP_ID)
    except metadata.PackageNotFoundError:
        return "unknown"


def recording_metadata(
    start_t: float, sample_rate_hz: float, circuit: FsrCircuit, version: str
) -> dict[str, str]:
    """Everything needed to interpret (or recompute) a recording later, as text."""
    return {
        "start_time_local": datetime.fromtimestamp(start_t).isoformat(timespec="seconds"),
        "start_t_unix": repr(start_t),
        "app_version": version,
        "sample_rate_hz": repr(sample_rate_hz),
        "circuit": "supply - FSR - A0 - fixed resistor - GND; ADC reference = supply",
        "fixed_resistor_ohm": repr(circuit.fixed_resistor_ohm),
        "supply_voltage_v": repr(circuit.supply_voltage_v),
        "adc_steps": repr(circuit.adc_steps),
        "voltage_formula": "voltage_v = adc_counts / adc_steps * supply_voltage_v",
        "resistance_formula": (
            "resistance_ohm = fixed_resistor_ohm * (adc_steps / adc_counts - 1); "
            "empty when adc_counts = 0 (not pressed)"
        ),
        "conductance_formula": (
            "conductance_us = 1e6 * adc_counts / ((adc_steps - adc_counts) * fixed_resistor_ohm)"
        ),
    }


def describe_status(message: StatusChanged) -> str:
    text = f"device {message.status.value}"
    return f"{text}: {message.detail}" if message.detail else text


class Recorder:
    def __init__(
        self,
        folder: Path,
        settings: RecordingSettings,
        sample_rate_hz: float,
        circuit: FsrCircuit,
        publish: Callable[[RecordingState], None],
        *,
        wall_clock: Callable[[], float] = time.time,
        clock: Callable[[], float] = time.perf_counter,
        version: str | None = None,
    ) -> None:
        """`publish` receives a RecordingState whenever something changes."""
        self._folder = folder
        self._settings = settings
        self._sample_rate_hz = sample_rate_hz
        self._circuit = circuit
        self._publish = publish
        self._wall_clock = wall_clock
        self._clock = clock
        self._version = version if version is not None else app_version()

        self._conn: sqlite3.Connection | None = None
        self._state = RecordingState(RecorderStatus.IDLE)
        self._buffer: list[database.SampleRow] = []
        self._last_flush = 0.0
        self._stop_at: float | None = None
        # Tracked even while idle:
        self._device_status = DeviceStatus.CONNECTING
        self._recent: deque[Sample] = deque(
            maxlen=max(1, math.ceil(sample_rate_hz * settings.idle_buffer_s))
        )
        """The last few seconds of samples while idle: samples taken after the Start
        click but handled before the Start command arrived are not lost."""

    @property
    def state(self) -> RecordingState:
        return self._state

    @property
    def recording(self) -> bool:
        return self._conn is not None

    def start(self, start_t: float | None = None) -> None:
        """Start a recording of the samples taken from `start_t` (default: now) on."""
        if self.recording:
            return  # already recording: ignore (e.g. a double click)
        if start_t is None:
            start_t = self._wall_clock()
        try:
            sqlite_path, _ = new_recording_paths(self._folder, datetime.fromtimestamp(start_t))
            sqlite_path = sqlite_path.resolve()
            conn = database.open_database(sqlite_path)
            database.write_metadata(
                conn,
                recording_metadata(start_t, self._sample_rate_hz, self._circuit, self._version),
            )
            database.insert_event(conn, start_t, "recording started")
            database.insert_event(conn, start_t, f"device {self._device_status.value}")
            conn.commit()
        except (OSError, sqlite3.Error) as e:
            log.exception("Could not start recording")
            self._set_state(RecordingState(RecorderStatus.IDLE, error=f"Could not start: {e}"))
            return
        self._conn = conn
        self._buffer = []
        self._stop_at = None
        self._last_flush = self._clock()
        log.info("Recording started: %s", sqlite_path)
        self._set_state(RecordingState(RecorderStatus.RECORDING, str(sqlite_path), start_t, 0))
        for sample in self._recent:  # samples taken after the click, handled before it
            self._add(sample)
        self._recent.clear()

    def set_stop_time(self, stop_t: float) -> None:
        """Only samples taken before `stop_t` will still be recorded.

        Samples taken at or after `stop_t` that are already buffered, or even already
        written (a write can happen between the click and this command), are removed.
        """
        self._stop_at = stop_t
        self._buffer = [row for row in self._buffer if row[0] < stop_t]
        if self._conn is None:
            return
        try:
            deleted = database.delete_samples_from(self._conn, stop_t)
        except sqlite3.Error as e:
            log.exception("Removing samples after the stop time failed")
            self._fail(f"Write failed, recording stopped: {e}")
            return
        if deleted:
            s = self._state
            self._state = RecordingState(
                s.status, s.sqlite_path, s.start_t, s.n_samples - deleted, s.error
            )

    def add_marker(self, t: float, number: int) -> bool:
        """Note a marker in the events of the current recording.

        Only within [start, stop) of a running recording; returns False otherwise
        (e.g. a click that raced with Stop).
        """
        start = self._state.start_t
        if not self.recording or start is None or t < start:
            return False
        if self._stop_at is not None and t >= self._stop_at:
            return False
        self._event(t, marker_text(number))
        return self.recording  # False if writing the event failed

    def handle(self, message: WorkerMessage) -> None:
        match message:
            case Sample():
                if self.recording:
                    self._add(message)
                else:
                    self._recent.append(message)
            case StatusChanged():
                self._device_status = message.status
                self._event(message.t, describe_status(message))

    def _add(self, sample: Sample) -> None:
        """Buffer a sample if it falls within [start, stop) of the recording."""
        start = self._state.start_t
        if start is None or sample.t < start:
            return
        if self._stop_at is not None and sample.t >= self._stop_at:
            return
        self._buffer.append(
            (
                sample.t,
                sample.t - start,
                sample.adc_counts,
                sample.n_raw,
                sample.voltage_v,
                sample.resistance_ohm,
                sample.conductance_us,
            )
        )

    def flush_if_due(self) -> None:
        if self.recording and self._clock() - self._last_flush >= self._settings.commit_interval_s:
            self.flush()

    def flush(self) -> None:
        """Write buffered samples to the database and commit."""
        conn = self._conn
        if conn is None:
            return
        self._last_flush = self._clock()
        try:
            database.insert_samples(conn, self._buffer)
            conn.commit()
        except sqlite3.Error as e:
            log.exception("Writing to the recording failed")
            self._fail(f"Write failed, recording stopped: {e}")
            return
        n = self._state.n_samples + len(self._buffer)
        self._buffer = []
        if n != self._state.n_samples:
            s = self._state
            self._set_state(RecordingState(RecorderStatus.RECORDING, s.sqlite_path, s.start_t, n))

    def stop(self) -> None:
        """Write the last batch, close the database cleanly."""
        conn = self._conn
        if conn is None:
            return
        self.flush()
        if self._conn is None:  # flush failed and already closed it
            return
        try:
            database.insert_event(conn, self._wall_clock(), "recording stopped")
            database.close_database(conn)
        except sqlite3.Error as e:
            log.exception("Closing the recording failed")
            self._fail(f"Closing failed: {e}")
            return
        self._conn = None
        s = self._state
        log.info("Recording stopped: %s (%d samples)", s.sqlite_path, s.n_samples)
        self._set_state(RecordingState(RecorderStatus.IDLE, s.sqlite_path, s.start_t, s.n_samples))

    def _event(self, t: float, text: str) -> None:
        if self._conn is None:
            return
        try:
            database.insert_event(self._conn, t, text)
        except sqlite3.Error as e:
            log.exception("Writing an event failed")
            self._fail(f"Write failed, recording stopped: {e}")

    def _fail(self, error: str) -> None:
        """Give up on the current recording, keeping what was already committed."""
        if self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.Error:
                log.exception("Closing after an error failed")
        self._conn = None
        self._buffer = []
        s = self._state
        self._set_state(
            RecordingState(RecorderStatus.IDLE, s.sqlite_path, s.start_t, s.n_samples, error)
        )

    def _set_state(self, state: RecordingState) -> None:
        self._state = state
        self._publish(state)


# --- thread loop -------------------------------------------------------------------------


class RecorderInbox(Protocol):
    """The queue with every message from the acquisition worker (a queue.Queue)."""

    def get(self, block: bool = True, timeout: float | None = None) -> WorkerMessage: ...

    def get_nowait(self) -> WorkerMessage: ...


class RecordingCommandSource(Protocol):
    """Start/Stop/marker commands from the GUI (a multiprocessing.Queue; queue.Queue
    in tests)."""

    def get_nowait(self) -> RecordingCommand: ...


def run_recorder(
    recorder: Recorder,
    inbox: RecorderInbox,
    commands: RecordingCommandSource,
    stop: threading.Event,
    keep_awake: Callable[[bool], None] | None = None,
) -> None:
    """Feed the recorder until `stop` is set; then finish an active recording.

    `keep_awake(recording)` is called after every round (see `keep_awake.py`:
    automatic Windows sleep is prevented while recording). It must be called from
    this thread, because Windows ties that request to the calling thread.

    Samples and commands arrive through different queues, so their order is not
    known. That is why Start/Stop carry the click time: the recorder keeps exactly the
    samples taken in [start, stop), whenever the commands are handled.

    On stop, all messages already in the inbox are still processed, so a recording
    contains every sample that was measured before the acquisition stopped.
    """
    while True:
        stopping = stop.is_set()  # read before draining, so nothing is missed
        handle_commands(recorder, inbox, commands)
        drain_inbox(recorder, inbox, timeout=0.0 if stopping else POLL_INTERVAL_S)
        recorder.flush_if_due()
        if keep_awake is not None:
            keep_awake(recorder.recording)
        if stopping:
            break
    recorder.stop()
    if keep_awake is not None:
        keep_awake(False)


def drain_inbox(recorder: Recorder, inbox: RecorderInbox, timeout: float) -> None:
    """Wait up to `timeout` for a message, then handle everything that is waiting."""
    try:
        if timeout > 0:
            recorder.handle(inbox.get(timeout=timeout))
        while True:
            recorder.handle(inbox.get_nowait())
    except queue.Empty:
        pass


def handle_commands(
    recorder: Recorder, inbox: RecorderInbox, commands: RecordingCommandSource
) -> None:
    while True:
        try:
            command = commands.get_nowait()
        except queue.Empty:
            return
        match command:
            case StartRecording():
                recorder.start(command.t)
            case StopRecording():
                # Samples taken before the click may still be in the inbox: handle
                # them first, then close.
                recorder.set_stop_time(command.t)
                drain_inbox(recorder, inbox, timeout=0.0)
                recorder.stop()
            case PlaceMarker():
                if not recorder.add_marker(command.t, command.number):
                    log.warning("Marker %d ignored: no recording running", command.number)
