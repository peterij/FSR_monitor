"""The interface every FSR device has (real Arduino or fake)."""

from typing import Protocol

from fsr_monitor.models import FsrReading


class FsrDevice(Protocol):
    """Failures are return values, not exceptions, so callers must handle them.

    - `open()`: connect; False if the device is not there.
    - `read()`: mean of all raw readings since the previous `read()`; None if the
      device is gone (the caller then closes it and tries `open()` again later).
    - `close()`: release the device; safe to call at any time, also twice.
    """

    def open(self) -> bool: ...

    def read(self) -> FsrReading | None: ...

    def close(self) -> None: ...
