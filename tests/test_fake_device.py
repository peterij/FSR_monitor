import pickle

import pytest
from fake_clock import FakeClock

from fsr_monitor.calibration import resistance_ohm
from fsr_monitor.config import FsrCircuit
from fsr_monitor.devices.base import FsrDevice
from fsr_monitor.devices.fake import (
    PEAK_FORCE_N,
    FakeFsrDevice,
    true_adc_counts,
    true_conductance_s,
    true_force_n,
)
from fsr_monitor.models import FsrReading

CIRCUIT = FsrCircuit()


def test_conforms_to_protocol() -> None:
    device: FsrDevice = FakeFsrDevice()  # Pyright checks this line
    assert device.open()
    assert isinstance(device.read(), FsrReading)
    device.close()
    device.close()  # twice is fine


def test_read_before_open_and_after_close_returns_none() -> None:
    device = FakeFsrDevice()
    assert device.read() is None
    device.open()
    device.close()
    assert device.read() is None


def test_press_cycle() -> None:
    assert true_force_n(0.0) == 0.0
    assert true_force_n(2.0) == pytest.approx(PEAK_FORCE_N)  # middle of the press
    assert true_force_n(5.0) == 0.0  # released
    assert true_force_n(12.0) == pytest.approx(PEAK_FORCE_N)  # next press
    assert all(0.0 <= true_force_n(t / 10) <= PEAK_FORCE_N for t in range(200))


def test_true_resistance_in_a_realistic_range() -> None:
    assert true_conductance_s(0.0) == 0.0
    assert 1 / true_conductance_s(1.0) == pytest.approx(50_000.0)
    assert 2_000.0 < 1 / true_conductance_s(PEAK_FORCE_N) < 10_000.0


def test_not_pressed_reads_zero() -> None:
    clock = FakeClock(start=5.0)  # between presses
    device = FakeFsrDevice(clock=clock, noise_counts=0.0)
    device.open()
    reading = device.read()
    assert reading is not None
    assert reading.adc_counts == 0.0


def test_averages_raw_readings_around_true_signal() -> None:
    clock = FakeClock(start=2.0)  # full press
    device = FakeFsrDevice(clock=clock, raw_rate_hz=1000.0, period_s=0.05, noise_counts=0.5)
    device.open()
    reading = device.read()
    assert reading is not None
    assert reading.n_raw == 50
    # Rounding down costs 0.5 count on average; the mean of 50 has ~0.1 count noise.
    assert reading.adc_counts == pytest.approx(true_adc_counts(2.0, CIRCUIT) - 0.5, abs=0.5)
    # The resistance computed from it matches the fake FSR's true resistance.
    true_r = 1 / true_conductance_s(PEAK_FORCE_N)
    assert resistance_ohm(reading.adc_counts, CIRCUIT) == pytest.approx(true_r, rel=0.01)


def test_counts_stay_within_adc_range() -> None:
    clock = FakeClock(start=0.0)
    device = FakeFsrDevice(clock=clock, noise_counts=3.0)
    device.open()
    for _ in range(200):
        reading = device.read()
        assert reading is not None
        assert 0.0 <= reading.adc_counts <= 1023.0
        clock.advance(0.05)


def test_deterministic_with_seed() -> None:
    def readings(seed: int) -> list[FsrReading | None]:
        clock = FakeClock(start=1.0)  # pressed, so the noise shows
        device = FakeFsrDevice(clock=clock, seed=seed)
        device.open()
        result: list[FsrReading | None] = []
        for _ in range(5):
            result.append(device.read())
            clock.advance(0.05)
        return result

    assert readings(1) == readings(1)
    assert readings(1) != readings(2)


def test_fail_after_reads_then_recovers() -> None:
    clock = FakeClock()
    device = FakeFsrDevice(clock=clock, fail_after_reads=3, outage_s=3.0)
    assert device.open()
    for _ in range(3):
        assert device.read() is not None
    assert device.read() is None  # unplugged
    assert device.read() is None  # stays gone until reopened
    clock.advance(1.0)
    assert not device.open()  # still unplugged
    clock.advance(2.5)
    assert device.open()  # plugged in again
    assert device.read() is not None


def test_outage_period() -> None:
    clock = FakeClock(start=0.0)
    device = FakeFsrDevice(clock=clock, outages=[(10.0, 20.0)])
    assert device.open()
    clock.advance(9.0)
    assert device.read() is not None
    clock.advance(2.0)  # t = 11
    assert device.read() is None
    assert not device.open()
    clock.advance(10.0)  # t = 21
    assert device.open()
    assert device.read() is not None


def test_unopened_device_is_picklable() -> None:
    # The acquisition process creates devices from a picklable factory.
    device = FakeFsrDevice(seed=3)
    assert isinstance(pickle.loads(pickle.dumps(device)), FakeFsrDevice)
