"""The real device: an Arduino Uno reading the FSR on A0, over USB serial (pyserial).

This is the only module that uses pyserial. The firmware
(`firmware/fsr_monitor/fsr_monitor.ino`) reads A0 1000 times per second and sends
every raw ADC count (0 ... 1023) as a text line; lines starting with `#` are
messages. Copied from Baro Pressure, which found the serial pitfalls noted below.

- `ArduinoDevice` implements the `FsrDevice` protocol. `read()` returns the mean
  of every complete line received since the previous `read()`, so the averaging
  window is the sample period (50 ms). The constructor never touches hardware, so the
  device (or a `functools.partial` of it) can be created cheaply and sent to the
  acquisition process.
- All pyserial calls sit in `PySerialConnection`, behind the small `SerialConnection`
  protocol; tests pass a fake connection instead.
- Failures are return values (`False` / `None`), never exceptions; only pyserial's
  own errors and `OSError` are caught (`DEVICE_ERRORS`), anything else is a bug and
  stays visible.
"""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import serial
from serial.tools import list_ports

from fsr_monitor.config import SerialSettings
from fsr_monitor.models import FsrReading

log = logging.getLogger(__name__)

# serial.SerialException is a subclass of OSError; both are listed for clarity.
DEVICE_ERRORS = (serial.SerialException, OSError)

ARDUINO_USB_VIDS = {
    0x2341: "Arduino",
    0x2A03: "Arduino (arduino.org)",
    0x1A86: "CH340 (Uno clone)",
    0x0403: "FTDI",
}
"""USB vendor ids of Arduino Unos and common clones, for finding the port."""

POLL_S = 0.02  # longest single wait for serial data (the port's fixed read timeout)

STARTUP_MESSAGE = "fsr_monitor firmware"  # first line after the Uno (re)starts
RESTART_GRACE_S = 2.0  # a board that did not restart: accept its readings after this
# (measured in Baro Pressure: the Uno's start-up line arrives 0.58 s after opening)

ADC_MAX_COUNT = 1023
"""The highest count the Uno's 10-bit ADC can report. A line that is not a whole
number in 0 ... 1023 is damaged (e.g. characters lost in transit), never a reading.
(Unlike Baro Pressure's sensor, the ADC cannot report anything above its range.)"""


class SerialConnection(Protocol):
    """An open serial port, as far as the device needs it."""

    def read(self, wait: bool) -> bytes:
        """All bytes that are waiting; if there are none and `wait` is True, wait up
        to `POLL_S` for at least one. Returns b"" if nothing arrived."""
        ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class PortInfo:
    device: str  # e.g. "COM5"
    vid: int | None  # USB vendor id; None for non-USB ports
    description: str


# --- pure helpers ----------------------------------------------------------------------


def find_arduino_port(ports: Sequence[PortInfo]) -> str | None:
    """The first port with an Arduino (or clone) USB vendor id, or None."""
    for port in sorted(ports, key=lambda p: p.device):
        if port.vid in ARDUINO_USB_VIDS:
            return port.device
    return None


def parse_reading(line: bytes) -> int | None:
    """`b"512\r"` -> 512; None for anything else (a message, a line cut off when the
    port was opened, a damaged line, or a number the 10-bit ADC cannot report)."""
    text = line.strip()
    if not text.isdigit() or len(text) > 4:  # only the digits 0-9: no sign, no point
        return None
    value = int(text)
    return value if value <= ADC_MAX_COUNT else None


# --- the device ------------------------------------------------------------------------


class ArduinoDevice:
    def __init__(
        self,
        settings: SerialSettings,
        connect: Callable[[], SerialConnection] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        """`connect` opens the port (default: the real one, see `connect_arduino`);
        `clock` measures timeouts (perf_counter: time.monotonic ticks every 15.6 ms on
        Windows)."""
        self._settings = settings
        self._connect = connect
        self._clock = clock
        self._conn: SerialConnection | None = None
        self._buffer = b""  # bytes after the last complete line
        self._last_data = 0.0  # clock time of the last reading received
        self._last_message = ""
        self._started = False  # the firmware's start-up line was seen since open()
        self._open_failed = False  # log only the first failed open() of an outage

    def open(self) -> bool:
        self.close()
        try:
            conn = self._connect() if self._connect is not None else connect_arduino(self._settings)
        except DEVICE_ERRORS as error:
            self._warn_open_failed(f"cannot open the serial port: {error}")
            return False
        self._conn = conn
        self._buffer = b""
        self._started = False
        # Opening the port restarts the Uno: wait for its first reading after the
        # firmware's start-up line. Found (Baro Pressure): readings sent *before* the
        # restart can still be waiting when the port opens; taking them as "connected"
        # was followed by 0.5 s of silence (the restart) and a needless reconnect. If
        # the board does not restart (no start-up line), readings count after
        # RESTART_GRACE_S.
        opened_at = self._clock()
        deadline = opened_at + self._settings.startup_timeout_s
        try:
            while self._clock() < deadline:
                readings = self._take_readings(conn.read(wait=True))
                if readings and (self._started or self._clock() - opened_at >= RESTART_GRACE_S):
                    self._last_data = self._clock()
                    if self._open_failed:
                        log.info("Arduino is back")
                    self._open_failed = False
                    return True  # those readings are older than the first sample: drop
        except DEVICE_ERRORS as error:
            self._warn_open_failed(f"reading the serial port failed: {error}")
            self.close()
            return False
        self._warn_open_failed(
            f"no readings within {self._settings.startup_timeout_s:g} s "
            "(firmware uploaded? right port?)"
        )
        self.close()
        return False

    def read(self) -> FsrReading | None:
        conn = self._conn
        if conn is None:
            return None
        try:
            readings = self._take_readings(conn.read(wait=False))
            while not readings:
                remaining = self._last_data + self._settings.no_data_timeout_s - self._clock()
                if remaining <= 0:
                    log.warning(
                        "No data from the Arduino for %.1f s", self._settings.no_data_timeout_s
                    )
                    return None
                readings = self._take_readings(conn.read(wait=True))
        except DEVICE_ERRORS as error:
            log.warning("Reading the Arduino failed: %s", error)
            return None
        self._last_data = self._clock()
        return FsrReading(adc_counts=sum(readings) / len(readings), n_raw=len(readings))

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except DEVICE_ERRORS as error:
                log.debug("Closing the serial port failed: %s", error)

    def _take_readings(self, data: bytes) -> list[int]:
        """Add received bytes; return the readings of all lines completed by them."""
        *lines, self._buffer = (self._buffer + data).split(b"\n")
        readings: list[int] = []
        for line in lines:
            if line.startswith(b"#"):
                self._message(line[1:].strip().decode("ascii", errors="replace"))
            elif (reading := parse_reading(line)) is not None:
                readings.append(reading)
        return readings

    def _message(self, text: str) -> None:
        """A '#' line from the firmware; logged once (errors repeat every second)."""
        if text.startswith(STARTUP_MESSAGE):
            self._started = True
        if text == self._last_message:
            return
        self._last_message = text
        if text.startswith("error"):
            log.warning("Arduino: %s", text)
        else:
            log.info("Arduino: %s", text)

    def _warn_open_failed(self, reason: str) -> None:
        if not self._open_failed:
            log.warning("Arduino not available: %s (retrying)", reason)
        self._open_failed = True


# --- pyserial (the real port) ----------------------------------------------------------


class PySerialConnection:
    """The only class that calls pyserial for reading.

    The port is configured once, when it is opened. Found (Baro Pressure, first
    hardware test): setting `timeout` on an open port makes pyserial reconfigure it;
    Windows then sends the line settings to the Uno's USB chip, which resets its
    serial port and drops the bytes in transit (25 % damaged lines when this was
    done on every read).
    """

    def __init__(self, port: str, baud_rate: int) -> None:
        self._serial = serial.Serial(port, baud_rate, timeout=POLL_S)

    def read(self, wait: bool) -> bytes:
        waiting = self._serial.in_waiting
        if waiting > 0:
            return self._serial.read(waiting)  # returns at once
        if not wait:
            return b""
        return self._serial.read(1)  # waits up to the timeout (POLL_S)

    def close(self) -> None:
        self._serial.close()


def available_ports() -> list[PortInfo]:
    return [PortInfo(p.device, p.vid, p.description) for p in list_ports.comports()]


def connect_arduino(settings: SerialSettings) -> PySerialConnection:
    """Open the configured port, or find the Arduino when `settings.port` is None.

    A new `serial.Serial` every time, so after an unplug or sleep the port is found
    and opened from scratch (no stale handle). Raises OSError if there is no Arduino.
    """
    port = settings.port
    if port is None:
        port = find_arduino_port(available_ports())
        if port is None:
            raise OSError("no Arduino USB serial port found")
    return PySerialConnection(port, settings.baud_rate)
