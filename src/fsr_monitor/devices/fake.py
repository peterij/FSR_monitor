"""Simulated Arduino + FSR, for development (`--fake`) and tests.

Someone presses the FSR every 10 s for 4 s (smooth up and down, up to 10 N); in
between nothing touches it, so the ADC reads 0. The fake FSR has a known "true"
force-conductance relation (power law, as real FSRs roughly follow), so a future
force calibration can be tested against it. Raw readings are whole ADC counts with
noise (seeded, so repeatable). It can simulate an unplugged device or laptop sleep
("outages") using an injected clock.
"""

import math
import time
from collections.abc import Callable, Sequence

import numpy as np

from fsr_monitor.config import FsrCircuit
from fsr_monitor.models import FsrReading

PRESS_PERIOD_S = 10.0
PRESS_DURATION_S = 4.0
PEAK_FORCE_N = 10.0
# The fake FSR's "real" behaviour: conductance G = G_AT_1N * F ** EXPONENT
# (1 N -> 50 kOhm, 10 N -> ~4 kOhm).
TRUE_G_AT_1N_S = 2.0e-5
TRUE_EXPONENT = 1.1


def true_force_n(t: float) -> float:
    """Force on the fake FSR: a smooth 4 s press every 10 s, zero in between."""
    phase = t % PRESS_PERIOD_S
    if phase >= PRESS_DURATION_S:
        return 0.0
    return PEAK_FORCE_N * math.sin(math.pi * phase / PRESS_DURATION_S) ** 2


def true_conductance_s(force_n: float) -> float:
    """Conductance (1 / resistance) of the fake FSR at a force; 0 = open circuit."""
    if force_n <= 0:
        return 0.0
    return TRUE_G_AT_1N_S * force_n**TRUE_EXPONENT


def true_adc_counts(t: float, circuit: FsrCircuit) -> float:
    """ADC count without noise or rounding (0 when not pressed)."""
    g = true_conductance_s(true_force_n(t))
    r_fix = circuit.fixed_resistor_ohm
    # V / Vcc = R_fix / (R_fix + R_fsr) = R_fix * G / (R_fix * G + 1)
    return circuit.adc_steps * r_fix * g / (r_fix * g + 1.0)


class FakeFsrDevice:
    def __init__(
        self,
        clock: Callable[[], float] = time.perf_counter,
        circuit: FsrCircuit | None = None,
        seed: int = 0,
        raw_rate_hz: float = 1000.0,
        period_s: float = 0.05,
        noise_counts: float = 0.5,
        fail_after_reads: int | None = None,
        outage_s: float = 3.0,
        outages: Sequence[tuple[float, float]] = (),
    ) -> None:
        """`outages`: (start, end) clock times when the device is gone.
        `fail_after_reads`: the device disappears for `outage_s` after that many reads.
        """
        self._clock = clock
        self._circuit = circuit if circuit is not None else FsrCircuit()
        self._rng = np.random.default_rng(seed)
        self._n_raw = max(1, round(raw_rate_hz * period_s))
        self._noise_counts = noise_counts
        self._fail_after_reads = fail_after_reads
        self._outage_s = outage_s
        self._outages = list(outages)
        self._reads = 0
        self._is_open = False

    def _in_outage(self, now: float) -> bool:
        return any(start <= now < end for start, end in self._outages)

    def open(self) -> bool:
        if self._in_outage(self._clock()):
            return False
        self._is_open = True
        return True

    def read(self) -> FsrReading | None:
        if not self._is_open:
            return None
        now = self._clock()
        self._reads += 1
        if self._fail_after_reads is not None and self._reads > self._fail_after_reads:
            self._outages.append((now, now + self._outage_s))
            self._fail_after_reads = None  # once
        if self._in_outage(now):
            self._is_open = False
            return None

        # Like the real ADC: whole counts, rounded down, within 0 ... 1023.
        exact = true_adc_counts(now, self._circuit)
        noisy = exact + self._rng.normal(0.0, self._noise_counts, self._n_raw)
        counts = np.clip(np.floor(noisy), 0, self._circuit.max_count)
        return FsrReading(adc_counts=float(counts.mean()), n_raw=self._n_raw)

    def close(self) -> None:
        self._is_open = False
