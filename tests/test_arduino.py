"""ArduinoDevice with a fake serial connection and a fake clock (no hardware)."""

import logging
from collections.abc import Callable

import pytest
import serial
from fake_clock import FakeClock

import fsr_monitor.devices.arduino as arduino
from fsr_monitor.config import SerialSettings
from fsr_monitor.devices.arduino import (
    POLL_S,
    RESTART_GRACE_S,
    ArduinoDevice,
    PortInfo,
    PySerialConnection,
    connect_arduino,
    find_arduino_port,
    parse_reading,
)
from fsr_monitor.devices.base import FsrDevice
from fsr_monitor.models import FsrReading

SETTINGS = SerialSettings(no_data_timeout_s=0.5, startup_timeout_s=4.0)
START = b"# fsr_monitor firmware 1: A0 every 1000 us\r\n"  # first line after the Uno restarts


class FakeConnection:
    """Returns scripted chunks of bytes, one per read(); when there is nothing and the
    caller waits, the clock advances by POLL_S (as if it waited)."""

    def __init__(self, clock: FakeClock, chunks: list[bytes] | None = None) -> None:
        self.clock = clock
        self.chunks = list(chunks or [])
        self.closed = False
        self.error: Exception | None = None

    def feed(self, *chunks: bytes) -> None:
        self.chunks.extend(chunks)

    def read(self, wait: bool) -> bytes:
        if self.error is not None:
            raise self.error
        if self.chunks:
            return self.chunks.pop(0)
        if wait:
            self.clock.advance(POLL_S)
        return b""

    def close(self) -> None:
        self.closed = True


class Harness:
    def __init__(self, first_chunks: list[bytes] | None = None) -> None:
        self.clock = FakeClock(100.0)
        self.conn = FakeConnection(self.clock, first_chunks)
        self.connects = 0
        self.connect_error: Exception | None = None
        self.device = ArduinoDevice(SETTINGS, self.connect, self.clock)

    def connect(self) -> FakeConnection:
        self.connects += 1
        if self.connect_error is not None:
            raise self.connect_error
        return self.conn


def lines(*counts: int) -> bytes:
    return b"".join(f"{c}\r\n".encode() for c in counts)


def opened(first: bytes = b"12\r\n" + lines(500)) -> Harness:
    """A harness whose device is open (the start-up lines are consumed)."""
    h = Harness([START, first])
    assert h.device.open()
    return h


def test_is_an_fsr_device() -> None:
    device: FsrDevice = ArduinoDevice(SETTINGS, Harness().connect)
    assert device.read() is None  # not opened: no data, no error


# --- pure helpers ----------------------------------------------------------------------


def test_parse_reading() -> None:
    assert parse_reading(b"512\r") == 512
    assert parse_reading(b"0") == 0
    assert parse_reading(b"1023\r") == 1023
    for bad in (b"", b"\r", b"# message", b"-5", b"+5", b"5.0", b"1e3", b"abc", b"5,6"):
        assert parse_reading(bad) is None


def test_values_the_adc_cannot_report_are_rejected() -> None:
    """A damaged line (characters lost or joined in transit) must not be averaged in."""
    for damaged in (b"1024", b"5121023", b"99999", b"00001"):
        assert parse_reading(damaged) is None


def test_find_arduino_port() -> None:
    bluetooth = PortInfo("COM3", None, "Standard Serial over Bluetooth link")
    uno = PortInfo("COM7", 0x2341, "Arduino Uno (COM7)")
    clone = PortInfo("COM5", 0x1A86, "USB-SERIAL CH340 (COM5)")
    assert find_arduino_port([bluetooth]) is None
    assert find_arduino_port([bluetooth, uno]) == "COM7"
    assert find_arduino_port([uno, clone, bluetooth]) == "COM5"  # first by name


# --- open -----------------------------------------------------------------------------


def test_open_waits_for_the_first_reading_after_the_restart(
    caplog: pytest.LogCaptureFixture,
) -> None:
    h = Harness()
    # Nothing for 1.6 s (bootloader), then the start-up message, then data.
    h.conn.feed(b"", b"", START, lines(500))
    with caplog.at_level(logging.INFO):
        assert h.device.open()
    assert "Arduino: fsr_monitor firmware 1: A0 every 1000 us" in caplog.text


def test_readings_from_before_the_restart_are_not_taken_as_connected() -> None:
    """Found in Baro Pressure: old readings waiting in the port when it opens were
    taken as "connected", followed by 0.5 s of silence (the restart) and a reconnect."""
    h = Harness()
    h.conn.feed(lines(500), b"", b"", START, lines(505))
    assert h.device.open()
    assert h.conn.chunks == []  # it did not stop at the old reading
    h.conn.feed(lines(510))
    assert h.device.read() == FsrReading(510.0, 1)


def test_a_board_that_does_not_restart_is_accepted_after_a_grace_period() -> None:
    clock = FakeClock(100.0)

    class Streaming(FakeConnection):
        """A board that keeps streaming (no restart, so no start-up line)."""

        def read(self, wait: bool) -> bytes:
            self.clock.advance(POLL_S)
            return lines(500)

    device = ArduinoDevice(SETTINGS, lambda: Streaming(clock), clock)
    assert device.open()
    assert RESTART_GRACE_S <= clock.now - 100.0 < RESTART_GRACE_S + 2 * POLL_S


def test_open_fails_without_readings_and_logs_once(caplog: pytest.LogCaptureFixture) -> None:
    h = Harness()
    with caplog.at_level(logging.WARNING):
        assert not h.device.open()
        assert h.clock.now >= 100.0 + SETTINGS.startup_timeout_s
        assert h.conn.closed
        assert not h.device.open()  # the worker retries every 2 s
    assert caplog.text.count("Arduino not available") == 1
    assert "no readings within 4 s" in caplog.text


def test_sensor_error_message_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    error = b"# error: something went wrong\r\n"
    h = Harness([error, error, error])
    with caplog.at_level(logging.WARNING):
        assert not h.device.open()
    assert caplog.text.count("Arduino: error: something went wrong") == 1


@pytest.mark.parametrize(
    "error", [serial.SerialException("could not open port 'COM5'"), OSError("gone")]
)
def test_open_fails_when_the_port_cannot_be_opened(
    error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    h = Harness()
    h.connect_error = error
    with caplog.at_level(logging.WARNING):
        assert not h.device.open()
        assert not h.device.open()
    assert caplog.text.count("Arduino not available") == 1
    h.connect_error = None
    h.conn.feed(START, lines(500))
    with caplog.at_level(logging.INFO):
        assert h.device.open()
    assert "Arduino is back" in caplog.text


def test_other_errors_are_not_hidden() -> None:
    h = Harness()
    h.connect_error = RuntimeError("bug")
    with pytest.raises(RuntimeError):
        h.device.open()


# --- read -----------------------------------------------------------------------------


def test_read_averages_every_line_since_the_previous_read() -> None:
    h = opened()
    h.conn.feed(lines(500, 502, 507))
    assert h.device.read() == FsrReading(503.0, 3)
    h.conn.feed(lines(0))
    assert h.device.read() == FsrReading(0.0, 1)


def test_a_damaged_line_is_not_averaged_in() -> None:
    h = opened()
    h.conn.feed(lines(500) + b"5021023\r\n" + lines(502))
    assert h.device.read() == FsrReading(501.0, 2)


def test_a_line_split_over_two_chunks_is_joined() -> None:
    h = opened()
    h.conn.feed(b"500\r\n10", b"23\r\n")
    assert h.device.read() == FsrReading(500.0, 1)
    assert h.device.read() == FsrReading(1023.0, 1)


def test_read_waits_briefly_for_a_line() -> None:
    h = opened()
    h.conn.feed(b"", b"", lines(500))  # arrives after 2 polls
    assert h.device.read() == FsrReading(500.0, 1)


def test_read_returns_none_when_the_data_stops(caplog: pytest.LogCaptureFixture) -> None:
    h = opened()
    start = h.clock.now
    with caplog.at_level(logging.WARNING):
        assert h.device.read() is None
    # Waits in POLL_S steps: the timeout is reached, at most one step later.
    waited = h.clock.now - start
    assert SETTINGS.no_data_timeout_s <= waited <= SETTINGS.no_data_timeout_s + POLL_S + 1e-9
    assert "No data from the Arduino" in caplog.text


def test_read_returns_none_on_a_serial_error() -> None:
    h = opened()
    h.conn.error = serial.SerialException("ClearCommError failed")  # unplugged
    assert h.device.read() is None


def test_messages_and_garbage_between_readings_are_skipped() -> None:
    h = opened()
    h.conn.feed(b"\x00\xff garbage\r\n# error: something\r\n" + lines(99))
    assert h.device.read() == FsrReading(99.0, 1)


def test_close_is_safe_twice_and_after_errors() -> None:
    h = opened()
    h.device.close()
    assert h.conn.closed
    h.device.close()
    assert h.device.read() is None


def test_reconnect_after_unplug() -> None:
    h = opened()
    h.conn.error = serial.SerialException("device disconnected")
    assert h.device.read() is None
    h.device.close()
    h.conn = FakeConnection(h.clock, [START, lines(500)])  # plugged in again
    assert h.device.open()
    assert h.connects == 2
    h.conn.feed(lines(600))
    assert h.device.read() == FsrReading(600.0, 1)


# --- opening the real port (pyserial replaced) ------------------------------------------


def fake_serial(calls: list[tuple[str, int]]) -> Callable[[str, int], object]:
    def make(port: str, baud_rate: int) -> object:
        calls.append((port, baud_rate))
        return object()

    return make


def test_connect_uses_the_configured_port_and_baud_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(arduino, "PySerialConnection", fake_serial(calls))
    connect_arduino(SerialSettings(port="COM9"))
    assert calls == [("COM9", 500_000)]


def test_connect_finds_the_arduino(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(arduino, "PySerialConnection", fake_serial(calls))
    monkeypatch.setattr(arduino, "available_ports", lambda: [PortInfo("COM4", 0x2341, "Uno")])
    connect_arduino(SerialSettings())
    assert calls == [("COM4", 500_000)]
    monkeypatch.setattr(arduino, "available_ports", list)
    with pytest.raises(OSError, match="no Arduino"):
        connect_arduino(SerialSettings())


class FakeSerial:
    """Stands in for serial.Serial: records how the port is configured."""

    def __init__(self, port: str, baudrate: int, timeout: float) -> None:
        self.opened_with = (port, baudrate, timeout)
        self.settings_changed = 0
        self.incoming = b""
        self.read_sizes: list[int] = []

    def __setattr__(self, name: str, value: object) -> None:
        if name in ("timeout", "baudrate") and "opened_with" in self.__dict__:
            self.__dict__["settings_changed"] += 1  # pyserial reconfigures the port
        super().__setattr__(name, value)

    @property
    def in_waiting(self) -> int:
        return len(self.incoming)

    def read(self, size: int) -> bytes:
        self.read_sizes.append(size)
        data, self.incoming = self.incoming[:size], self.incoming[size:]
        return data

    def close(self) -> None:
        pass


def test_the_real_port_is_configured_once_and_never_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression (Baro Pressure, first hardware test): changing the timeout on every read made the
    Uno's USB chip reset its serial port and drop bytes."""
    created: list[FakeSerial] = []

    def make(port: str, baudrate: int, timeout: float) -> FakeSerial:
        created.append(FakeSerial(port, baudrate, timeout))
        return created[-1]

    monkeypatch.setattr(arduino.serial, "Serial", make)
    conn = PySerialConnection("COM9", 500_000)
    (port,) = created
    assert port.opened_with == ("COM9", 500_000, POLL_S)
    port.incoming = b"512\r\n1023\r\n0\r\n12345678\r\n"
    assert conn.read(wait=False) == b"512\r\n1023\r\n0\r\n12345678\r\n"  # everything waiting
    assert conn.read(wait=False) == b""  # nothing waiting: no read call at all
    assert conn.read(wait=True) == b""  # waits (fixed timeout) for one byte
    assert port.read_sizes == [24, 1]
    assert port.settings_changed == 0
