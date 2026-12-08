import math
import queue
import sqlite3
import threading
from pathlib import Path

import pytest
from fake_clock import FakeClock
from make_recording import CIRCUIT, T0, make_recording, sample_values

from fsr_monitor.config import RecordingSettings
from fsr_monitor.keep_awake import ES_CONTINUOUS, ES_SYSTEM_REQUIRED, SleepBlocker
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
)
from fsr_monitor.storage import database
from fsr_monitor.workers.recorder import Recorder, run_recorder

PRESSED = (512.0, 50, 2.5, 10_000.0, 100.0)  # adc_counts, n_raw, V, Ohm, uS


def s(t: float) -> Sample:
    return Sample(t, *PRESSED)


class Harness:
    """A Recorder with fake clocks, a temporary folder and a list of published states."""

    def __init__(self, folder: Path) -> None:
        self.wall = FakeClock(T0)
        self.mono = FakeClock(0.0)
        self.states: list[RecordingState] = []
        self.recorder = Recorder(
            folder,
            RecordingSettings(commit_interval_s=1.0),
            20.0,
            CIRCUIT,
            self.states.append,
            wall_clock=self.wall,
            clock=self.mono,
            version="test",
        )

    def sample(self, dt: float = 0.05) -> Sample:
        """Advance both clocks by dt and hand the recorder one sample."""
        self.wall.advance(dt)
        self.mono.advance(dt)
        sample = Sample(self.wall.now, *PRESSED)
        self.recorder.handle(sample)
        return sample

    @property
    def path(self) -> Path:
        assert self.recorder.state.sqlite_path is not None
        return Path(self.recorder.state.sqlite_path)


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


def messages(h: Harness) -> list[str]:
    return [m for _, m in database.read_events(h.path)]


def test_start_creates_file_with_metadata(h: Harness, tmp_path: Path) -> None:
    h.recorder.start()
    assert h.recorder.recording
    assert h.states[-1].status == RecorderStatus.RECORDING
    assert h.states[-1].start_t == T0
    assert h.path.parent == tmp_path.resolve()
    assert h.path.name.startswith("recording_") and h.path.suffix == ".sqlite"
    meta = database.read_metadata(h.path)
    assert meta["start_t_unix"] == repr(T0)
    assert meta["sample_rate_hz"] == "20.0"
    assert meta["app_version"] == "test"
    assert meta["fixed_resistor_ohm"] == "10000.0"
    assert meta["supply_voltage_v"] == "5.0"
    assert meta["adc_steps"] == "1024"
    assert "resistance_formula" in meta and "conductance_formula" in meta
    assert messages(h)[:2] == ["recording started", "device connecting"]


def test_status_before_start_is_in_the_events_but_not_repeated(h: Harness) -> None:
    h.recorder.handle(StatusChanged(DeviceStatus.CONNECTED, T0 - 20))
    h.recorder.start()
    h.recorder.handle(StatusChanged(DeviceStatus.RECONNECTING, T0 + 3, "no data"))
    h.recorder.stop()
    assert messages(h) == [
        "recording started",
        "device connected",
        "device reconnecting: no data",
        "recording stopped",
    ]


def test_samples_before_start_are_not_recorded(h: Harness) -> None:
    h.sample()  # taken 1 s before the start click
    h.wall.advance(1.0)
    h.recorder.start()
    h.recorder.stop()
    assert database.read_samples(h.path) == []


def test_stop_writes_last_batch_and_closes(h: Harness) -> None:
    h.recorder.start()
    sent = [h.sample() for _ in range(7)]
    h.recorder.stop()
    assert not h.recorder.recording
    rows = database.read_samples(h.path)
    assert [r[0] for r in rows] == [x.t for x in sent]
    assert rows[0][1] == pytest.approx(0.05)  # t_elapsed since start
    assert rows[0][2:] == PRESSED
    final = h.states[-1]
    assert final.status == RecorderStatus.IDLE
    assert final.n_samples == 7
    assert final.error is None
    assert messages(h)[-1] == "recording stopped"


def test_not_pressed_resistance_is_stored_as_unknown(h: Harness) -> None:
    h.recorder.start(T0)
    h.recorder.handle(Sample(T0, 0.0, 50, 0.0, math.nan, 0.0))
    h.recorder.stop()
    (row,) = database.read_samples(h.path)
    assert row[2:5] == (0.0, 50, 0.0)
    assert math.isnan(row[5])
    assert row[6] == 0.0


def test_samples_are_written_in_batches(h: Harness) -> None:
    h.recorder.start()
    for _ in range(10):  # 0.5 s of samples
        h.sample()
        h.recorder.flush_if_due()
    assert database.read_samples(h.path) == []  # not yet: interval is 1 s
    for _ in range(10):  # now 1.0 s
        h.sample()
        h.recorder.flush_if_due()
    assert len(database.read_samples(h.path)) == 20
    assert h.states[-1].n_samples == 20


def test_disconnect_during_recording_logs_event_and_continues(h: Harness) -> None:
    h.recorder.start()
    h.sample()
    h.recorder.handle(StatusChanged(DeviceStatus.RECONNECTING, T0 + 1))
    h.wall.advance(5.0)  # gap: no samples while the device is gone
    h.recorder.handle(StatusChanged(DeviceStatus.CONNECTED, T0 + 6))
    h.sample()
    assert h.recorder.recording
    h.recorder.stop()
    assert len(database.read_samples(h.path)) == 2
    assert "device reconnecting" in messages(h)
    assert "device connected" in messages(h)


def test_double_start_and_idle_stop_are_ignored(h: Harness) -> None:
    h.recorder.stop()  # idle: nothing happens
    assert h.states == []
    h.recorder.start()
    first = h.path
    h.recorder.start()
    assert h.path == first
    h.recorder.stop()
    assert len(list(first.parent.glob("*.sqlite"))) == 1


def test_start_failure_reports_error(tmp_path: Path) -> None:
    blocker = tmp_path / "not_a_folder"
    blocker.write_text("x")
    states: list[RecordingState] = []
    recorder = Recorder(blocker, RecordingSettings(), 20.0, CIRCUIT, states.append, version="test")
    recorder.start()  # must not raise
    assert not recorder.recording
    assert states[-1].status == RecorderStatus.IDLE
    assert states[-1].error is not None and states[-1].error.startswith("Could not start")


def test_write_failure_stops_recording_with_error(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    h.recorder.start()
    h.sample()
    h.recorder.flush()

    def broken(conn: sqlite3.Connection, rows: object) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(database, "insert_samples", broken)
    h.sample()
    h.recorder.flush()
    assert not h.recorder.recording
    assert h.states[-1].error is not None and "disk I/O error" in h.states[-1].error
    assert h.states[-1].n_samples == 1
    monkeypatch.undo()
    assert len(database.read_samples(h.path)) == 1  # what was committed is kept


# --- recording window [start, stop) ----------------------------------------------------


def test_samples_handled_before_start_command_are_kept(h: Harness) -> None:
    """Samples taken after the click but handled before the Start command arrived."""
    for i in range(-3, 3):  # T0-3 ... T0+2
        h.recorder.handle(s(T0 + i))
    h.recorder.start(T0)  # the click was at T0
    h.recorder.stop()
    assert [r[0] for r in database.read_samples(h.path)] == [T0, T0 + 1, T0 + 2]


def test_samples_after_stop_time_are_not_recorded(h: Harness) -> None:
    h.recorder.start(T0)
    h.recorder.set_stop_time(T0 + 2)
    for i in range(5):
        h.recorder.handle(s(T0 + i))
    h.recorder.stop()
    assert [r[0] for r in database.read_samples(h.path)] == [T0, T0 + 1]


def test_stop_time_drops_already_buffered_later_samples(h: Harness) -> None:
    h.recorder.start(T0)
    for i in range(5):
        h.recorder.handle(s(T0 + i))
    h.recorder.set_stop_time(T0 + 2)  # Stop command handled late
    h.recorder.stop()
    assert [r[0] for r in database.read_samples(h.path)] == [T0, T0 + 1]


def test_stop_time_removes_already_written_later_samples(h: Harness) -> None:
    h.recorder.start(T0)
    for i in range(5):
        h.recorder.handle(s(T0 + i))
    h.recorder.flush()  # written before the Stop command arrived
    assert h.states[-1].n_samples == 5
    h.recorder.set_stop_time(T0 + 3)
    h.recorder.stop()
    assert [r[0] for r in database.read_samples(h.path)] == [T0, T0 + 1, T0 + 2]
    assert h.states[-1].n_samples == 3


def test_start_time_is_the_click_time(h: Harness) -> None:
    h.recorder.start(T0 - 0.3)
    assert h.recorder.state.start_t == T0 - 0.3
    h.recorder.handle(s(T0))
    h.recorder.stop()
    assert database.read_samples(h.path)[0][1] == pytest.approx(0.3)  # t_elapsed


# --- markers ------------------------------------------------------------------------------


def test_marker_is_noted_in_events(h: Harness) -> None:
    h.recorder.start(T0)
    assert h.recorder.add_marker(T0 + 2.5, 1)
    assert h.recorder.add_marker(T0 + 7.0, 2)
    h.recorder.stop()
    events = database.read_events(h.path)
    assert (T0 + 2.5, "marker 1") in events
    assert (T0 + 7.0, "marker 2") in events


def test_marker_outside_a_recording_is_ignored(h: Harness) -> None:
    assert h.recorder.add_marker(T0, 1) is False  # idle
    h.recorder.start(T0 + 10)
    assert h.recorder.add_marker(T0 + 5, 2) is False  # before the start
    h.recorder.set_stop_time(T0 + 20)
    assert h.recorder.add_marker(T0 + 25, 3) is False  # after the stop click
    h.recorder.stop()
    assert not any(m.startswith("marker") for m in messages(h))


# --- test helper --------------------------------------------------------------------------


def test_make_recording_helper(tmp_path: Path) -> None:
    path = make_recording(tmp_path, 40)
    rows = database.read_samples(path)
    assert len(rows) == 40
    assert rows[3][2:] == sample_values(3)
    assert math.isnan(rows[10][5])  # every 10th sample is "not pressed"
    assert "device reconnecting: no data" in [m for _, m in database.read_events(path)]


# --- thread loop -----------------------------------------------------------------------


def start_thread(
    h: Harness, keep_awake: SleepBlocker | None = None
) -> tuple[
    "queue.Queue[WorkerMessage]",
    "queue.Queue[RecordingCommand]",
    threading.Event,
    threading.Thread,
]:
    inbox: queue.Queue[WorkerMessage] = queue.Queue()
    commands: queue.Queue[RecordingCommand] = queue.Queue()
    stop = threading.Event()
    args = (h.recorder, inbox, commands, stop)
    if keep_awake is not None:
        args = (*args, keep_awake.set_blocked)
    thread = threading.Thread(target=run_recorder, args=args)
    thread.start()
    return inbox, commands, stop, thread


def test_run_recorder_thread(h: Harness) -> None:
    inbox, commands, stop, thread = start_thread(h)
    # Commands and samples arrive through different queues, in any order: the click
    # times decide what is recorded.
    commands.put(StartRecording(T0))
    commands.put(PlaceMarker(T0 + 2, 1))
    commands.put(StopRecording(T0 + 5))
    for i in range(-2, 8):  # T0-2 ... T0+7; only T0 ... T0+4 are inside [start, stop)
        inbox.put(s(T0 + i))
    stop.set()
    thread.join(5.0)
    assert not thread.is_alive()
    assert [r[0] for r in database.read_samples(h.path)] == [T0 + i for i in range(5)]
    assert (T0 + 2, "marker 1") in database.read_events(h.path)


def test_stopping_the_thread_closes_an_active_recording(h: Harness) -> None:
    inbox, commands, stop, thread = start_thread(h)
    commands.put(StartRecording(T0))
    # Wait until the recording has started, then send samples and stop the thread
    # without a StopRecording command (as on app exit).
    for _ in range(100):
        if h.recorder.recording:
            break
        threading.Event().wait(0.01)
    for i in range(3):
        inbox.put(s(T0 + i))
    stop.set()
    thread.join(5.0)
    assert not h.recorder.recording
    assert len(database.read_samples(h.path)) == 3
    assert messages(h)[-1] == "recording stopped"


def test_run_recorder_prevents_sleep_only_while_recording(h: Harness) -> None:
    calls: list[int] = []

    def fake_windows(flags: int) -> int:
        calls.append(flags)
        return 1

    blocker = SleepBlocker(fake_windows)
    _, commands, stop, thread = start_thread(h, blocker)

    def wait_until_blocked(expected: bool) -> None:
        for _ in range(200):
            if blocker.blocked == expected:
                return
            threading.Event().wait(0.01)
        raise AssertionError(f"blocked did not become {expected}")

    commands.put(StartRecording(T0))
    wait_until_blocked(True)
    commands.put(StopRecording(T0 + 1))
    wait_until_blocked(False)

    # Closing the app during a recording also allows sleep again.
    commands.put(StartRecording(T0 + 2))
    wait_until_blocked(True)
    stop.set()
    thread.join(5.0)
    assert not blocker.blocked
    assert calls == [ES_CONTINUOUS | ES_SYSTEM_REQUIRED, ES_CONTINUOUS] * 2
