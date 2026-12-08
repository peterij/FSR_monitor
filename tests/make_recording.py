"""Create real recording files for tests, with the real Recorder and fake clocks."""

from pathlib import Path

from fake_clock import FakeClock

from fsr_monitor.calibration import make_sample
from fsr_monitor.config import FsrCircuit, RecordingSettings
from fsr_monitor.models import DeviceStatus, FsrReading, RecordingState, Sample, StatusChanged
from fsr_monitor.workers.recorder import Recorder

T0 = 1_764_763_200.0  # 2025-12-03 13:00:00 UTC
CIRCUIT = FsrCircuit()


def sample_at(t: float, i: int) -> Sample:
    """Sample number i: easy to check. Every 10th sample is "not pressed" (count 0,
    resistance unknown)."""
    counts = 0.0 if i % 10 == 0 else float(i % 1000) + 0.5
    return make_sample(t, FsrReading(adc_counts=counts, n_raw=50), CIRCUIT)


def sample_values(i: int) -> tuple[float, int, float, float, float]:
    """(adc_counts, n_raw, voltage_v, resistance_ohm, conductance_us) of sample i."""
    s = sample_at(0.0, i)
    return (s.adc_counts, s.n_raw, s.voltage_v, s.resistance_ohm, s.conductance_us)


def make_recording(folder: Path, n_samples: int, rate_hz: float = 20.0) -> Path:
    """A finished recording with `n_samples` samples and a short disconnect halfway."""
    wall = FakeClock(T0)
    states: list[RecordingState] = []
    recorder = Recorder(
        folder, RecordingSettings(), rate_hz, CIRCUIT, states.append, wall_clock=wall,
        clock=FakeClock(0.0), version="test",
    )  # fmt: skip
    recorder.handle(StatusChanged(DeviceStatus.CONNECTED, T0 - 5))
    recorder.start(T0)
    for i in range(n_samples):
        t = T0 + i / rate_hz
        recorder.handle(sample_at(t, i))
        if i == n_samples // 2:
            recorder.handle(StatusChanged(DeviceStatus.RECONNECTING, t, "no data"))
            recorder.handle(StatusChanged(DeviceStatus.CONNECTED, t))
    wall.now = T0 + n_samples / rate_hz
    recorder.stop()
    path = states[-1].sqlite_path
    assert path is not None
    return Path(path)
