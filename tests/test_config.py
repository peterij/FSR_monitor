from collections.abc import Callable
from pathlib import Path

import pytest

from fsr_monitor.config import (
    AcquisitionSettings,
    Config,
    FsrCircuit,
    PlotSettings,
    RecordingSettings,
    SerialSettings,
)


def test_defaults_are_valid() -> None:
    config = Config()
    assert config.acquisition.sample_rate_hz == 20.0
    assert config.acquisition.period_s == pytest.approx(0.05)
    assert config.serial.port is None
    assert config.serial.baud_rate == 500_000
    assert config.circuit.fixed_resistor_ohm == 10_000.0
    assert config.circuit.max_count == 1023
    assert config.data_dir == Path("recordings")


@pytest.mark.parametrize(
    "make",
    [
        lambda: SerialSettings(port=""),
        lambda: SerialSettings(baud_rate=0),
        lambda: SerialSettings(no_data_timeout_s=0),
        lambda: SerialSettings(startup_timeout_s=0),
        lambda: FsrCircuit(fixed_resistor_ohm=0),
        lambda: FsrCircuit(supply_voltage_v=0),
        lambda: FsrCircuit(supply_voltage_v=50),
        lambda: FsrCircuit(adc_steps=1),
        lambda: AcquisitionSettings(sample_rate_hz=0),
        lambda: AcquisitionSettings(sample_rate_hz=500),
        lambda: AcquisitionSettings(reconnect_interval_s=0),
        lambda: AcquisitionSettings(max_catch_up_s=-1),
        lambda: PlotSettings(windows_s=()),
        lambda: PlotSettings(windows_s=(30.0, 10.0), default_window_s=30.0),
        lambda: PlotSettings(windows_s=(-1.0, 10.0), default_window_s=10.0),
        lambda: PlotSettings(default_window_s=42.0),
        lambda: PlotSettings(history_s=60.0),
        lambda: RecordingSettings(commit_interval_s=0),
        lambda: RecordingSettings(idle_buffer_s=0),
    ],
)
def test_invalid_values_raise(make: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        make()


def test_explicit_port_is_accepted() -> None:
    assert SerialSettings(port="COM5").port == "COM5"
