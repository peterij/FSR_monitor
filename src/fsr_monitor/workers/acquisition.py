"""AcquisitionWorker: reads the device at a fixed rate and survives outages.

`step()` does one piece of work and returns how long to wait before the next call;
`run()` repeats `step()` and waits. Tests call `step()` directly with a fake clock,
so they need no threads and no real waiting.

Timing: a monotonic deadline advances by exactly one period per sample, so the rate
does not drift. Up to `max_catch_up_s` behind (a short hiccup) the missed samples are
read straight away; further behind (laptop sleep) they are skipped.

"Device gone" is a normal state: status RECONNECTING, close, try `open()` again every
`reconnect_interval_s`, forever.

The worker has no commands yet (no zero, no calibration): a command queue is added
together with the force calibration.
"""

import logging
import time
from collections.abc import Callable
from typing import Protocol

from fsr_monitor.calibration import make_sample
from fsr_monitor.config import AcquisitionSettings, FsrCircuit
from fsr_monitor.devices.base import FsrDevice
from fsr_monitor.models import DeviceStatus, StatusChanged, WorkerMessage

log = logging.getLogger(__name__)

SHORT_WAIT_S = 0.1  # waits up to this long use time.sleep (precise on Windows)


class MessageSink(Protocol):
    """Where the worker publishes its output (e.g. a queue)."""

    def put(self, item: WorkerMessage, /) -> None: ...


class StopSignal(Protocol):
    """A threading.Event or multiprocessing.Event (or something that acts like one)."""

    def is_set(self) -> bool: ...

    def wait(self, timeout: float | None = None) -> bool: ...


class AcquisitionWorker:
    def __init__(
        self,
        device: FsrDevice,
        settings: AcquisitionSettings,
        circuit: FsrCircuit,
        messages: MessageSink,
        *,
        # perf_counter: monotonic and precise (time.monotonic ticks every 15.6 ms on Windows)
        monotonic: Callable[[], float] = time.perf_counter,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._device = device
        self._settings = settings
        self._circuit = circuit
        self._messages = messages
        self._monotonic = monotonic
        self._wall_clock = wall_clock

        self._status: DeviceStatus | None = None
        self._connected = False
        self._next_open_at = 0.0  # monotonic time of the next open() attempt
        self._deadline = 0.0  # monotonic time of the next sample
        self._started = False

    @property
    def status(self) -> DeviceStatus | None:
        return self._status

    def step(self) -> float:
        """Do one piece of work; return the time (s) to wait before the next step."""
        if not self._started:
            self._started = True
            self._set_status(DeviceStatus.CONNECTING)

        now = self._monotonic()
        if not self._connected:
            return self._try_open(now)

        if now < self._deadline:
            return self._deadline - now
        if now - self._deadline > self._settings.max_catch_up_s:
            missed = int((now - self._deadline) / self._settings.period_s)
            log.warning("%.1f s behind (sleep?): skipping %d samples", now - self._deadline, missed)
            self._deadline = now

        # Timestamp of the deadline (not of this moment), so samples that are caught
        # up after a hiccup are still evenly spaced in time. Wall time is taken
        # together with `now`, before read(): found in Baro Pressure, taking it after
        # read() added the read's duration (2-34 ms) and even reordered samples.
        t = self._wall_clock() - (now - self._deadline)
        reading = self._device.read()
        if reading is None:
            self._lose_device(now, "no data from the device")
            return self._settings.reconnect_interval_s

        self._publish(make_sample(t, reading, self._circuit))
        self._deadline += self._settings.period_s
        return max(0.0, self._deadline - self._monotonic())

    def run(self, stop: StopSignal) -> None:
        """Repeat `step()` until `stop` is set; then close the device."""
        try:
            while not stop.is_set():
                wait = self.step()
                if wait <= SHORT_WAIT_S:
                    time.sleep(wait)  # precise; Event.wait wakes in 15.6 ms steps
                else:
                    stop.wait(wait)  # long wait, but wake up at once on stop
        finally:
            self._device.close()
            self._connected = False
            self._set_status(DeviceStatus.STOPPED)

    def _try_open(self, now: float) -> float:
        if now < self._next_open_at:
            return self._next_open_at - now
        if self._device.open():
            self._connected = True
            self._deadline = self._monotonic()
            self._set_status(DeviceStatus.CONNECTED)
            return 0.0
        self._device.close()
        self._next_open_at = now + self._settings.reconnect_interval_s
        self._set_status(DeviceStatus.RECONNECTING, "device not found")
        return self._settings.reconnect_interval_s

    def _lose_device(self, now: float, detail: str) -> None:
        self._device.close()
        self._connected = False
        self._next_open_at = now + self._settings.reconnect_interval_s
        self._set_status(DeviceStatus.RECONNECTING, detail)

    def _set_status(self, status: DeviceStatus, detail: str = "") -> None:
        if status == self._status:
            return
        self._status = status
        log.info("Device status: %s %s", status.value, detail)
        self._publish(StatusChanged(status, self._wall_clock(), detail))

    def _publish(self, message: WorkerMessage) -> None:
        self._messages.put(message)
