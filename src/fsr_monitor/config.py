"""Settings of the app: names and frozen (unchangeable) dataclasses.

Every dataclass checks its values in `__post_init__` and raises `ValueError` for
invalid ones, so a typo is found at start-up and not in the middle of a measurement.
"""

from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "FSR Monitor"  # window title
APP_ID = "fsr-monitor"  # command name, log file name
AUTHOR = "Peter IJsselhof"


@dataclass(frozen=True)
class SerialSettings:
    """USB serial connection to the Arduino."""

    port: str | None = None  # e.g. "COM5"; None = find the Arduino automatically
    # 500000 baud is exact on the Uno's 16 MHz clock (115200 is 2-3.5 % off).
    baud_rate: int = 500_000
    # No data for this long while connected = Arduino gone (unplugged, sleep).
    no_data_timeout_s: float = 0.5
    # Opening the port restarts the Uno (bootloader ~1.6 s, then the sketch starts):
    # wait this long for the first reading.
    startup_timeout_s: float = 4.0

    def __post_init__(self) -> None:
        if self.port is not None and not self.port.strip():
            raise ValueError("port must be None (automatic) or a name such as 'COM5'")
        if self.baud_rate <= 0:
            raise ValueError(f"baud_rate must be positive, got {self.baud_rate}")
        if self.no_data_timeout_s <= 0:
            raise ValueError(f"no_data_timeout_s must be positive, got {self.no_data_timeout_s}")
        if self.startup_timeout_s <= 0:
            raise ValueError(f"startup_timeout_s must be positive, got {self.startup_timeout_s}")


@dataclass(frozen=True)
class FsrCircuit:
    """The voltage divider: FSR from the supply to A0, a fixed resistor from A0 to GND.

    The Uno's ADC uses the supply as its reference, so the resistance does not depend
    on the exact supply voltage; only the voltage shown does (USB gives ~4.8-5.1 V).
    """

    fixed_resistor_ohm: float = 10_000.0
    supply_voltage_v: float = 5.0  # nominal; only used for the voltage shown
    adc_steps: int = 1024  # 10-bit ADC: counts 0 ... 1023

    def __post_init__(self) -> None:
        if self.fixed_resistor_ohm <= 0:
            raise ValueError(f"fixed_resistor_ohm must be positive, got {self.fixed_resistor_ohm}")
        if not 0 < self.supply_voltage_v <= 10:
            raise ValueError(f"supply_voltage_v must be in (0, 10], got {self.supply_voltage_v}")
        if self.adc_steps < 2:
            raise ValueError(f"adc_steps must be at least 2, got {self.adc_steps}")

    @property
    def max_count(self) -> int:
        """Highest count the ADC can report (1023 for 10 bits)."""
        return self.adc_steps - 1


@dataclass(frozen=True)
class AcquisitionSettings:
    """How often samples are made and how outages are handled."""

    sample_rate_hz: float = 20.0  # one sample = mean of all raw readings in 1/rate s
    reconnect_interval_s: float = 2.0  # wait between attempts to open the device
    max_catch_up_s: float = 1.0  # further behind (laptop sleep): skip missed samples

    def __post_init__(self) -> None:
        if not 0 < self.sample_rate_hz <= 100:
            raise ValueError(f"sample_rate_hz must be in (0, 100], got {self.sample_rate_hz}")
        if self.reconnect_interval_s <= 0:
            raise ValueError(
                f"reconnect_interval_s must be positive, got {self.reconnect_interval_s}"
            )
        if self.max_catch_up_s < 0:
            raise ValueError(f"max_catch_up_s must be >= 0, got {self.max_catch_up_s}")

    @property
    def period_s(self) -> float:
        return 1.0 / self.sample_rate_hz


@dataclass(frozen=True)
class PlotSettings:
    """Time windows the user can choose and the history kept in memory.

    The y-axis settings per plot are added in step 4, once the plots are chosen.
    """

    windows_s: tuple[float, ...] = (
        30.0,
        60.0,
        120.0,
        300.0,
        600.0,
        900.0,
        1800.0,
        3600.0,
        2 * 3600.0,
        3 * 3600.0,
        5 * 3600.0,
    )
    default_window_s: float = 300.0
    history_s: float = 6 * 3600.0  # older points are dropped from the plots (not from files)

    def __post_init__(self) -> None:
        if not self.windows_s:
            raise ValueError("windows_s must not be empty")
        if any(w <= 0 for w in self.windows_s):
            raise ValueError(f"windows_s must be positive, got {self.windows_s}")
        if list(self.windows_s) != sorted(set(self.windows_s)):
            raise ValueError(f"windows_s must be increasing, got {self.windows_s}")
        if self.default_window_s not in self.windows_s:
            raise ValueError(f"default_window_s {self.default_window_s} not in windows_s")
        if self.history_s < self.windows_s[-1]:
            raise ValueError("history_s must be at least the largest window")


@dataclass(frozen=True)
class RecordingSettings:
    """How recordings are written (by the recorder thread in the acquisition process)."""

    commit_interval_s: float = 1.0  # a crash loses at most this much data
    # While idle, the recorder keeps this many seconds of samples: samples taken after
    # the Start click but handled before the Start command arrived are not lost.
    idle_buffer_s: float = 5.0

    def __post_init__(self) -> None:
        if self.commit_interval_s <= 0:
            raise ValueError(f"commit_interval_s must be positive, got {self.commit_interval_s}")
        if self.idle_buffer_s <= 0:
            raise ValueError(f"idle_buffer_s must be positive, got {self.idle_buffer_s}")


@dataclass(frozen=True)
class Config:
    serial: SerialSettings = field(default_factory=SerialSettings)
    circuit: FsrCircuit = field(default_factory=FsrCircuit)
    acquisition: AcquisitionSettings = field(default_factory=AcquisitionSettings)
    plots: PlotSettings = field(default_factory=PlotSettings)
    recording: RecordingSettings = field(default_factory=RecordingSettings)
    data_dir: Path = Path("recordings")  # recordings and log file
