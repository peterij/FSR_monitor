"""Hardware check for the Arduino + FSR (run by the user, never by tests).

    uv run python scripts/check_arduino.py               # ports, raw stream, 20 Hz samples
    uv run python scripts/check_arduino.py --port COM5   # a specific port
    uv run python scripts/check_arduino.py --watch 120   # + unplug/replug test (120 s)

Close the FSR Monitor app first: only one program can open the serial port.
Follow the instructions it prints (do not touch the FSR in the first test, press it
a few times in the second). Paste the complete output into the chat.
"""

import argparse
import logging
import statistics
import sys
import threading
import time
from collections import Counter
from datetime import datetime

from fsr_monitor.calibration import conductance_us, resistance_ohm, voltage_v
from fsr_monitor.config import AcquisitionSettings, FsrCircuit, SerialSettings
from fsr_monitor.devices.arduino import (
    ARDUINO_USB_VIDS,
    STARTUP_MESSAGE,
    ArduinoDevice,
    available_ports,
    connect_arduino,
    find_arduino_port,
    parse_reading,
)
from fsr_monitor.models import Sample, WorkerMessage
from fsr_monitor.workers.acquisition import AcquisitionWorker

CIRCUIT = FsrCircuit()


def section(title: str) -> None:
    print(f"\n=== {title} ===", flush=True)


def stats(values: list[float], fmt: str) -> str:
    if not values:
        return "no values"
    sd = statistics.stdev(values) if len(values) > 1 else 0.0
    return (
        f"mean {format(statistics.fmean(values), fmt)}, sd {format(sd, fmt)}, "
        f"min {format(min(values), fmt)}, max {format(max(values), fmt)}"
    )


def diff_noise(values: list[float]) -> float:
    """Noise estimate that ignores slow changes: sd of successive differences / sqrt(2)."""
    diffs = [b - a for a, b in zip(values, values[1:], strict=False)]
    return statistics.stdev(diffs) / 2**0.5 if len(diffs) > 1 else float("nan")


def describe_counts(counts: float) -> str:
    """A count with the voltage, resistance and conductance it means."""
    r = resistance_ohm(counts, CIRCUIT)
    r_text = "open (not pressed)" if r != r else f"{r / 1000:.2f} kOhm"  # NaN check
    return (
        f"{counts:.1f} counts = {voltage_v(counts, CIRCUIT):.3f} V, R = {r_text}, "
        f"G = {conductance_us(counts, CIRCUIT):.1f} uS"
    )


def list_ports() -> None:
    section("Serial ports")
    ports = available_ports()
    if not ports:
        print("No serial ports at all. Is the Arduino plugged in (and its driver installed)?")
    for p in ports:
        vid = f"{p.vid:04X}" if p.vid is not None else "----"
        kind = ARDUINO_USB_VIDS.get(p.vid, "") if p.vid is not None else ""
        print(f"{p.device:8} VID {vid}  {p.description}  {kind}")
    print(f"Automatically chosen: {find_arduino_port(ports)}")


def raw_stream(settings: SerialSettings, seconds: float) -> bool:
    section(f"Raw stream, {seconds:g} s: do NOT touch the FSR")
    try:
        conn = connect_arduino(settings)
    except OSError as error:
        print(f"Cannot open the port: {error}")
        return False
    try:
        opened = time.perf_counter()
        buffer = b""
        first_data: float | None = None
        readings: list[int] = []
        bad: list[bytes] = []
        messages = 0
        started = False  # the firmware's start-up line was seen
        old = 0  # readings from before the Uno restarted (not counted)
        while True:
            now = time.perf_counter()
            if first_data is None and now - opened > settings.startup_timeout_s + 2:
                if messages:
                    print("The firmware runs (messages above) but sends no readings.")
                else:
                    print("No readings at all. Firmware uploaded? Right port? Baud rate?")
                return False
            if first_data is not None and now - first_data > seconds:
                break
            *lines, buffer = (buffer + conn.read(wait=True)).split(b"\n")
            for line in lines:
                if line.startswith(b"#"):
                    messages += 1
                    text = line[1:].decode(errors="replace").strip()
                    started = started or text.startswith(STARTUP_MESSAGE)
                    print(f"[{now - opened:6.2f} s] message: {text}")
                elif (reading := parse_reading(line)) is not None:
                    # Count from the first reading after the start-up line (or after 2 s
                    # for a board that does not restart). Found on the first hardware
                    # run: counting from an old reading waiting in the port put the
                    # 1.6 s restart into the duration (840/s instead of 1000/s).
                    if not started and now - opened < 2.0:
                        old += 1
                        continue
                    if first_data is None:
                        first_data = time.perf_counter()
                        print(f"[{first_data - opened:6.2f} s] first reading after the restart")
                    readings.append(reading)
                elif line.strip():
                    bad.append(line.strip())
        duration = time.perf_counter() - (first_data or opened)
    finally:
        conn.close()
    print(f"Readings from before the restart (ignored): {old}")
    print(f"Readings: {len(readings)} in {duration:.2f} s = {len(readings) / duration:.1f} per s")
    print(f"Unreadable lines: {len(bad)}" + (f", e.g. {bad[:3]}" if bad else ""))
    values = [float(r) for r in readings]
    print(f"ADC counts: {stats(values, '.2f')}")
    common = ", ".join(f"{c}: {n}x" for c, n in Counter(readings).most_common(5))
    print(f"Most frequent counts: {common}")
    if values:
        print(f"Mean: {describe_counts(statistics.fmean(values))}")
        print(wiring_verdict(readings))
    return True


def wiring_verdict(untouched: list[int]) -> str:
    """With the FSR untouched, the 10 kOhm resistor pulls A0 to GND: (almost) all 0."""
    nonzero = sum(1 for r in untouched if r > 2) / len(untouched)
    if nonzero < 0.01:
        return "Wiring OK: A0 reads 0 while the FSR is untouched."
    return (
        f"WIRING PROBLEM: {100 * nonzero:.0f} % of the readings are above 2 counts while "
        "the FSR is untouched (max "
        f"{max(untouched)}). A0 seems to float: check that the 10 kOhm resistor connects "
        "A0 to GND (or the FSR was touched during this test)."
    )


def samples_20hz(settings: SerialSettings, seconds: float) -> None:
    section(f"20 Hz samples through ArduinoDevice, {seconds:g} s: press the FSR a few times")
    print("Press lightly, then harder, release, repeat. Starts now.", flush=True)
    device = ArduinoDevice(settings)
    if not device.open():
        print("open() failed (see the log lines above)")
        return
    period = AcquisitionSettings().period_s
    n_raw: list[int] = []
    counts: list[float] = []
    read_ms: list[float] = []
    try:
        deadline = time.perf_counter()
        end = deadline + seconds
        while deadline < end:
            deadline += period
            time.sleep(max(0.0, deadline - time.perf_counter()))
            start = time.perf_counter()
            reading = device.read()
            read_ms.append((time.perf_counter() - start) * 1000)
            if reading is None:
                print("read() returned None: the data stopped")
                return
            n_raw.append(reading.n_raw)
            counts.append(reading.adc_counts)
    finally:
        device.close()
    print(f"Samples: {len(n_raw)}")
    print(f"Raw readings per sample: {stats([float(n) for n in n_raw], '.1f')}")
    print(f"ADC counts per sample: {stats(counts, '.2f')}")
    print(f"  noise per 20 Hz sample (slow changes removed): {diff_noise(counts):.3f} counts")
    released = [c for c in counts if c < 0.5]
    print(f"Samples with the FSR released (count < 0.5): {len(released)} of {len(counts)}")
    if counts:
        print(f"Highest sample: {describe_counts(max(counts))}")
        pressed = [c for c in counts if c >= 0.5]
        if pressed:
            print(f"Lowest pressed sample: {describe_counts(min(pressed))}")
    print(f"Time spent in read() (ms): {stats(read_ms, '.2f')}")


class PrintingSink:
    """Collects samples per second and prints status changes at once."""

    def __init__(self) -> None:
        self.samples = 0
        self.n_raw = 0

    def put(self, item: WorkerMessage, /) -> None:
        if isinstance(item, Sample):
            self.samples += 1
            self.n_raw += item.n_raw
        else:  # StatusChanged
            stamp = datetime.fromtimestamp(item.t).strftime("%H:%M:%S.%f")[:-3]
            print(f"{stamp}  status {item.status.value} {item.detail}", flush=True)


def watch(settings: SerialSettings, seconds: float) -> None:
    section(f"Unplug/replug test with the real acquisition worker, {seconds:g} s")
    print("Unplug the USB cable for ~10 s, plug it back in, and repeat if you like.")
    print("Every second: samples received (should be 20) and raw readings (~1000).")
    sink = PrintingSink()
    worker = AcquisitionWorker(ArduinoDevice(settings), AcquisitionSettings(), CIRCUIT, sink)
    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(stop,))
    thread.start()
    try:
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            time.sleep(1.0)
            stamp = datetime.now().strftime("%H:%M:%S")
            print(f"{stamp}  {sink.samples:3d} samples, {sink.n_raw:5d} raw", flush=True)
            sink.samples = sink.n_raw = 0
    finally:
        stop.set()
        thread.join()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--port", default=None, help="e.g. COM5 (default: find the Arduino)")
    parser.add_argument("--seconds", type=float, default=10.0, help="duration of each test")
    parser.add_argument("--watch", type=float, default=0.0, metavar="SECONDS")
    args = parser.parse_args()
    settings = SerialSettings(port=args.port)

    # Show the device's own log lines (open failures, firmware messages).
    logging.basicConfig(level=logging.INFO, format="  log: %(levelname)s %(message)s")
    print(f"check_arduino at {datetime.now():%Y-%m-%d %H:%M:%S}, Python {sys.version.split()[0]}")
    print(f"Serial: {settings}")
    print(f"Circuit: {CIRCUIT}")
    list_ports()
    if not raw_stream(settings, args.seconds):
        return 1
    samples_20hz(settings, args.seconds)
    if args.watch > 0:
        watch(settings, args.watch)
    return 0


if __name__ == "__main__":
    sys.exit(main())
