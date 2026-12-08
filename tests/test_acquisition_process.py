"""Tests with a real child process (spawn) and the fake device. Slower (~1 s each)."""

import contextlib
import functools
import pickle
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from fsr_monitor.app_logging import log_file_path
from fsr_monitor.config import AcquisitionSettings, Config, FsrCircuit
from fsr_monitor.devices.arduino import ArduinoDevice
from fsr_monitor.devices.fake import FakeFsrDevice
from fsr_monitor.main import device_factory
from fsr_monitor.models import (
    AppMessage,
    DeviceStatus,
    RecorderStatus,
    RecordingState,
    Sample,
    StatusChanged,
)
from fsr_monitor.storage import database
from fsr_monitor.workers.acquisition_process import AcquisitionProcess, StopOrOrphaned

FAKE = functools.partial(FakeFsrDevice, seed=1)
SETTINGS = AcquisitionSettings()
CIRCUIT = FsrCircuit()


def collect(process: AcquisitionProcess, seconds: float) -> list[AppMessage]:
    result: list[AppMessage] = []
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        with contextlib.suppress(queue.Empty):
            result.append(process.messages.get(timeout=0.05))
    return result


def samples(messages: list[AppMessage]) -> list[Sample]:
    return [m for m in messages if isinstance(m, Sample)]


def test_measures_and_stops_cleanly(tmp_path: Path) -> None:
    process = AcquisitionProcess(FAKE, SETTINGS, CIRCUIT, tmp_path)
    process.start()
    try:
        messages = collect(process, 3.0)  # includes the start-up time of the child
        assert len(samples(messages)) > 20
    finally:
        left = process.stop()
    assert not process.is_alive()
    statuses = [m.status for m in left if isinstance(m, StatusChanged)]
    assert statuses[-1] == DeviceStatus.STOPPED
    log = log_file_path(tmp_path).read_text(encoding="utf-8")
    assert "Acquisition process stopped" in log


def test_no_samples_lost_while_the_gui_does_not_read(tmp_path: Path) -> None:
    process = AcquisitionProcess(FAKE, SETTINGS, CIRCUIT, tmp_path)
    process.start()
    try:
        collect(process, 2.5)  # wait until it measures
        time.sleep(3.0)  # the "GUI" is blocked (e.g. window drag)
        messages = collect(process, 0.5)
    finally:
        process.stop()
    got = samples(messages)
    assert len(got) >= 3.4 * 20
    gaps = [b.t - a.t for a, b in zip(got, got[1:], strict=False)]
    assert max(gaps) < 0.06  # no hole in the data


def test_factory_from_main_is_picklable_and_does_not_open_the_device() -> None:
    factory = device_factory(Config(), fake=True)
    assert isinstance(pickle.loads(pickle.dumps(factory))(), FakeFsrDevice)
    real = device_factory(Config(), fake=False)
    device = pickle.loads(pickle.dumps(real))()  # creating it opens nothing
    assert isinstance(device, ArduinoDevice)
    assert device.read() is None  # not opened
    device.close()


def test_stop_or_orphaned() -> None:
    event = threading.Event()
    parent_alive = True
    signal = StopOrOrphaned(event, lambda: parent_alive)
    assert not signal.is_set()
    assert not signal.wait(0.01)
    parent_alive = False
    assert signal.is_set()
    assert signal.wait(10.0)  # returns at once


ORPHAN_SCRIPT = """
import sys, time
from pathlib import Path
from fsr_monitor.config import AcquisitionSettings, FsrCircuit
from fsr_monitor.devices.fake import FakeFsrDevice
from fsr_monitor.workers.acquisition_process import AcquisitionProcess

if __name__ == "__main__":
    process = AcquisitionProcess(
        FakeFsrDevice, AcquisitionSettings(), FsrCircuit(), Path(sys.argv[1])
    )
    process.start()
    print("started", flush=True)
    time.sleep(60)
"""


def test_child_stops_when_parent_is_killed(tmp_path: Path) -> None:
    script = tmp_path / "parent.py"
    script.write_text(ORPHAN_SCRIPT)
    parent = subprocess.Popen(
        [sys.executable, str(script), str(tmp_path)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert parent.stdout is not None
        assert parent.stdout.readline().strip() == "started"
        log = log_file_path(tmp_path)
        deadline = time.perf_counter() + 15.0
        while "connected" not in (log.read_text(encoding="utf-8") if log.exists() else ""):
            assert time.perf_counter() < deadline, "child did not start"
            time.sleep(0.1)
    finally:
        parent.kill()  # like Task Manager: no clean-up in the parent
        parent.wait()
    deadline = time.perf_counter() + 5.0
    while "Acquisition process stopped" not in log.read_text(encoding="utf-8"):
        assert time.perf_counter() < deadline, "child kept running without its parent"
        time.sleep(0.1)


def recording_states(messages: list[AppMessage]) -> list[RecordingState]:
    return [m for m in messages if isinstance(m, RecordingState)]


def test_recording_in_the_child_process(tmp_path: Path) -> None:
    """Start, marker and stop through the GUI's Control methods; the file holds exactly
    the samples in [start, stop) and the marker."""
    process = AcquisitionProcess(FAKE, SETTINGS, CIRCUIT, tmp_path)
    process.start()
    try:
        collect(process, 2.5)
        start = time.time()
        process.start_recording(start)
        process.place_marker(start + 0.5, 1)
        collect(process, 2.0)
        stop = time.time()
        process.stop_recording(stop)
        messages = collect(process, 1.0)
    finally:
        process.stop()
    final = recording_states(messages)[-1]
    assert final.status == RecorderStatus.IDLE and final.error is None
    assert final.sqlite_path is not None
    path = Path(final.sqlite_path)
    rows = database.read_samples(path)
    assert final.n_samples == len(rows) >= 0.9 * 20 * (stop - start)
    assert all(start <= r[0] < stop for r in rows)
    assert (start + 0.5, "marker 1") in database.read_events(path)
    assert database.read_metadata(path)["fixed_resistor_ohm"] == "10000.0"


def test_stopping_the_process_closes_an_active_recording(tmp_path: Path) -> None:
    process = AcquisitionProcess(FAKE, SETTINGS, CIRCUIT, tmp_path)
    process.start()
    try:
        collect(process, 2.5)
        process.start_recording(time.time())
        collect(process, 1.5)
    finally:
        left = process.stop()  # as on app exit: no StopRecording
    final = recording_states(left)[-1]
    assert final.status == RecorderStatus.IDLE and final.sqlite_path is not None
    path = Path(final.sqlite_path)
    assert database.read_events(path)[-1][1] == "recording stopped"
    assert database.count_samples(path) == final.n_samples > 20
    wal = path.with_name(path.name + "-wal")
    assert not wal.exists() or wal.stat().st_size == 0  # closed cleanly
