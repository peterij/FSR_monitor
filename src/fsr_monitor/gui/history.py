"""SampleHistory: the data the plots show, in numpy arrays.

The arrays have room for twice the capacity. New samples are written at the end;
when the end is reached the newest `capacity` samples are moved to the front (once
per `capacity` appends, so cheap on average). The data is always one contiguous
block sorted by time, so `np.searchsorted` finds the visible part quickly.
"""

import math

import numpy as np

from fsr_monitor.gui.util import FloatArray
from fsr_monitor.models import Sample

CHANNELS = ("voltage_v", "conductance_us")


class SampleHistory:
    def __init__(self, capacity: int) -> None:
        if capacity < 1:
            raise ValueError(f"capacity must be >= 1, got {capacity}")
        self._capacity = capacity
        self._t = np.empty(2 * capacity)
        self._values = {name: np.empty(2 * capacity) for name in CHANNELS}
        self._start = 0
        self._end = 0

    def __len__(self) -> int:
        return self._end - self._start

    @property
    def t(self) -> FloatArray:
        """Unix times, oldest first (a view: do not modify)."""
        return self._t[self._start : self._end]

    def values(self, channel: str) -> FloatArray:
        return self._values[channel][self._start : self._end]

    @property
    def oldest(self) -> float | None:
        return float(self._t[self._start]) if len(self) else None

    def drop_before(self, t_min: float) -> None:
        """Drop all points older than `t_min`."""
        self._start += int(np.searchsorted(self.t, t_min))

    def append(self, sample: Sample) -> None:
        self._append_row(
            sample.t,
            {"voltage_v": sample.voltage_v, "conductance_us": sample.conductance_us},
        )

    def append_gap(self, t: float) -> None:
        """A NaN row: the plot line is broken here (device was gone)."""
        if len(self) > 0 and not math.isnan(self._values["voltage_v"][self._end - 1]):
            self._append_row(t, dict.fromkeys(CHANNELS, math.nan))

    def clear(self) -> None:
        self._start = self._end = 0

    def _append_row(self, t: float, values: dict[str, float]) -> None:
        if len(self) > 0 and t < self._t[self._end - 1]:
            return  # keep the block sorted; should not happen
        if len(self) == self._capacity:
            self._start += 1  # drop the oldest
        if self._end == len(self._t):  # no room at the end: move to the front
            n = len(self)
            self._t[:n] = self._t[self._start : self._end]
            for array in self._values.values():
                array[:n] = array[self._start : self._end]
            self._start, self._end = 0, n
        self._t[self._end] = t
        for name, value in values.items():
            self._values[name][self._end] = value
        self._end += 1
