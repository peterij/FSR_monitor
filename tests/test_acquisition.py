import math
import queue
import threading
import time

import pytest
from fake_clock import FakeClock

from fsr_monitor.calibration import resistance_ohm
from fsr_monitor.config import AcquisitionSettings, FsrCircuit
from fsr_monitor.devices.fake import FakeFsrDevice, true_adc_counts
from fsr_monitor.models import DeviceStatus, FsrReading, Sample, StatusChanged, WorkerMessage
from fsr_monitor.workers.acquisition import AcquisitionWorker

WALL_OFFSET = 1.7e9  # wall clock = fake monotonic clock + this
PERIOD = 0.05
CIRCUIT = FsrCircuit()


class Harness:
    """A worker on a fake device, with a fake clock and a real queue."""

    def __init__(
        self,
        *,
        noise_counts: float = 0.5,
        fail_after_reads: int | None = None,
        outage_s: float = 3.0,
        outages: tuple[tuple[float, float], ...] = (),
    ) -> None:
        self.clock = FakeClock(start=0.0)
        self.device = FakeFsrDevice(
            clock=self.clock,
            noise_counts=noise_counts,
            fail_after_reads=fail_after_reads,
            outage_s=outage_s,
            outages=outages,
        )
        self.messages: queue.Queue[WorkerMessage] = queue.Queue()
        self.worker = AcquisitionWorker(
            self.device,
            AcquisitionSettings(sample_rate_hz=20.0, reconnect_interval_s=2.0, max_catch_up_s=1.0),
            CIRCUIT,
            self.messages,
            monotonic=self.clock,
            wall_clock=lambda: self.clock() + WALL_OFFSET,
        )

    def run_for(self, seconds: float) -> None:
        """Call step() and advance the clock by the returned wait, like run() would."""
        end = self.clock.now + seconds
        while True:
            wait = self.worker.step()
            if self.clock.now + wait > end + 1e-9:
                self.clock.now = end
                return
            self.clock.advance(wait)

    def drain(self) -> list[WorkerMessage]:
        result: list[WorkerMessage] = []
        while True:
            try:
                result.append(self.messages.get_nowait())
            except queue.Empty:
                return result


def samples(messages: list[WorkerMessage]) -> list[Sample]:
    return [m for m in messages if isinstance(m, Sample)]


def statuses(messages: list[WorkerMessage]) -> list[DeviceStatus]:
    return [m.status for m in messages if isinstance(m, StatusChanged)]


def test_start_publishes_status_and_connects() -> None:
    h = Harness()
    h.worker.step()
    assert statuses(h.drain()) == [DeviceStatus.CONNECTING, DeviceStatus.CONNECTED]


def test_samples_at_fixed_rate_without_drift() -> None:
    h = Harness()
    h.run_for(10.0)
    got = samples(h.drain())
    assert len(got) == pytest.approx(200, abs=1)
    gaps = [b.t - a.t for a, b in zip(got, got[1:], strict=False)]
    assert all(g == pytest.approx(PERIOD, abs=1e-6) for g in gaps)
    assert got[0].n_raw == 50


def test_samples_carry_converted_values() -> None:
    h = Harness(noise_counts=0.0)
    h.run_for(10.0)
    got = samples(h.drain())
    pressed = [s for s in got if s.adc_counts > 0]
    released = [s for s in got if s.adc_counts == 0]
    assert pressed and released  # the fake presses 4 s out of every 10 s
    for s in pressed:
        assert s.voltage_v == pytest.approx(s.adc_counts / 1024 * 5.0)
        assert s.resistance_ohm == pytest.approx(resistance_ohm(s.adc_counts, CIRCUIT))
        assert s.conductance_us == pytest.approx(1e6 / s.resistance_ohm)
        # Without noise every raw reading is the same whole count.
        assert s.adc_counts == math.floor(true_adc_counts(s.t - WALL_OFFSET, CIRCUIT))
    for s in released:
        assert s.voltage_v == 0.0
        assert math.isnan(s.resistance_ohm)
        assert s.conductance_us == 0.0


def test_unplug_reconnects_and_keeps_running() -> None:
    h = Harness(fail_after_reads=30, outage_s=5.0)
    h.run_for(1.0)
    assert h.worker.status == DeviceStatus.CONNECTED
    h.run_for(2.0)
    assert h.worker.status == DeviceStatus.RECONNECTING
    h.run_for(10.0)  # outage over; reconnects at the next 2 s retry
    assert h.worker.status == DeviceStatus.CONNECTED
    messages = h.drain()
    assert statuses(messages) == [
        DeviceStatus.CONNECTING,
        DeviceStatus.CONNECTED,
        DeviceStatus.RECONNECTING,
        DeviceStatus.CONNECTED,
    ]
    got = samples(messages)
    gap = max(b.t - a.t for a, b in zip(got, got[1:], strict=False))
    assert 5.0 <= gap <= 7.5  # outage + at most one retry interval
    assert got[-1].t == pytest.approx(h.clock.now + WALL_OFFSET, abs=PERIOD)


def test_device_missing_at_start_is_retried_every_interval() -> None:
    h = Harness(outages=((0.0, 5.0),))
    waits = [h.worker.step()]
    assert h.worker.status == DeviceStatus.RECONNECTING
    assert waits[0] == pytest.approx(2.0)
    h.run_for(4.5)  # retries at t = 2 and 4 fail (outage until 5); t = 6 works
    assert h.worker.status == DeviceStatus.RECONNECTING
    h.run_for(2.0)
    assert h.worker.status == DeviceStatus.CONNECTED
    assert statuses(h.drain()) == [
        DeviceStatus.CONNECTING,
        DeviceStatus.RECONNECTING,
        DeviceStatus.CONNECTED,
    ]


def test_small_delay_is_caught_up_without_loss() -> None:
    h = Harness()
    h.run_for(1.0)
    h.clock.advance(0.5)  # e.g. the process did not get CPU time for 0.5 s
    h.run_for(1.0)
    got = samples(h.drain())
    gaps = [b.t - a.t for a, b in zip(got, got[1:], strict=False)]
    assert all(g == pytest.approx(PERIOD, abs=1e-6) for g in gaps)
    assert len(got) == pytest.approx(2.5 / PERIOD, abs=1)


def test_large_delay_skips_missed_samples() -> None:
    h = Harness()
    h.run_for(1.0)
    h.clock.advance(30.0)  # laptop sleep
    h.run_for(1.0)
    got = samples(h.drain())
    assert len(got) == pytest.approx(2.0 / PERIOD, abs=2)
    assert max(b.t - a.t for a, b in zip(got, got[1:], strict=False)) == pytest.approx(
        30.0, abs=0.1
    )


def test_run_in_thread_stops_cleanly() -> None:
    messages: queue.Queue[WorkerMessage] = queue.Queue()
    device = FakeFsrDevice()
    worker = AcquisitionWorker(device, AcquisitionSettings(), CIRCUIT, messages)
    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(stop,))
    thread.start()
    time.sleep(0.5)
    stop.set()
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    got: list[WorkerMessage] = []
    while not messages.empty():
        got.append(messages.get_nowait())
    assert 5 <= len(samples(got)) <= 15  # ~10 at 20 Hz in 0.5 s
    assert statuses(got)[-1] == DeviceStatus.STOPPED
    assert device.read() is None  # closed


class SlowDevice:
    """A device whose read() takes a varying time (Baro Pressure's Uno: 2-34 ms)."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.reads = 0

    def open(self) -> bool:
        return True

    def read(self) -> FsrReading:
        self.reads += 1
        self.clock.advance(0.034 if self.reads % 2 else 0.002)
        return FsrReading(adc_counts=512.0, n_raw=50)

    def close(self) -> None:
        pass


def test_timestamps_do_not_include_the_time_read_takes() -> None:
    """Found in Baro Pressure: the read's duration ended up in the timestamps, so
    samples were unevenly spaced and sometimes out of order."""
    clock = FakeClock(start=0.0)
    messages: queue.Queue[WorkerMessage] = queue.Queue()
    worker = AcquisitionWorker(
        SlowDevice(clock),
        AcquisitionSettings(),
        CIRCUIT,
        messages,
        monotonic=clock,
        wall_clock=lambda: clock() + WALL_OFFSET,
    )
    for _ in range(30):
        clock.advance(worker.step())
    times: list[float] = []
    while not messages.empty():
        message = messages.get_nowait()
        if isinstance(message, Sample):
            times.append(message.t)
    assert len(times) > 20
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    assert gaps == pytest.approx([PERIOD] * len(gaps), abs=1e-6)  # was 0.018 and 0.082
