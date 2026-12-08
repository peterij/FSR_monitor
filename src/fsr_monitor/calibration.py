"""Voltage and FSR resistance from the ADC count. Pure functions, no I/O.

Circuit: supply (Vcc) - FSR - A0 - R_fix - GND. The voltage at A0 is
    V = Vcc * R_fix / (R_fix + R_fsr)
and the ADC (reference = Vcc) reports count = V / Vcc * 1024 (rounded down, 0 ... 1023).
So
    V     = count / 1024 * Vcc
    R_fsr = R_fix * (Vcc - V) / V = R_fix * (1024 / count - 1)
The resistance needs no value of Vcc: supply variations cancel.

Force (N) from a calibration with known weights is added later (non-linear fit).
"""

import math

from fsr_monitor.config import FsrCircuit
from fsr_monitor.models import FsrReading, Sample


def voltage_v(adc_counts: float, circuit: FsrCircuit) -> float:
    """Voltage at A0, assuming the nominal supply voltage."""
    return adc_counts / circuit.adc_steps * circuit.supply_voltage_v


def resistance_ohm(adc_counts: float, circuit: FsrCircuit) -> float:
    """FSR resistance, or NaN when unknown.

    A count of 0 (nothing pressed: the FSR is practically an open circuit) gives no
    resistance: it is somewhere above R_fix * 1023, which is not a number to show.
    NaN in, NaN out.
    """
    if not adc_counts > 0:  # also catches NaN
        return math.nan
    return circuit.fixed_resistor_ohm * (circuit.adc_steps / adc_counts - 1.0)


def make_sample(t: float, reading: FsrReading, circuit: FsrCircuit) -> Sample:
    """A sample with all converted values, from a device reading."""
    return Sample(
        t=t,
        adc_counts=reading.adc_counts,
        n_raw=reading.n_raw,
        voltage_v=voltage_v(reading.adc_counts, circuit),
        resistance_ohm=resistance_ohm(reading.adc_counts, circuit),
    )
