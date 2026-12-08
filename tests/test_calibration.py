import math

import pytest

from fsr_monitor.calibration import conductance_us, make_sample, resistance_ohm, voltage_v
from fsr_monitor.config import FsrCircuit
from fsr_monitor.models import FsrReading

CIRCUIT = FsrCircuit()  # 10 kOhm, 5 V, 10 bits


def test_voltage() -> None:
    assert voltage_v(0.0, CIRCUIT) == 0.0
    assert voltage_v(512.0, CIRCUIT) == pytest.approx(2.5)
    assert voltage_v(1023.0, CIRCUIT) == pytest.approx(5.0 * 1023 / 1024)


def test_resistance_equal_to_fixed_resistor_at_half_scale() -> None:
    # Half the supply at A0: FSR and fixed resistor are equal.
    assert resistance_ohm(512.0, CIRCUIT) == pytest.approx(10_000.0)


def test_resistance_follows_the_divider_formula() -> None:
    for r_fsr in (300.0, 4_000.0, 50_000.0, 1_000_000.0):
        counts = 1024 * 10_000.0 / (10_000.0 + r_fsr)
        assert resistance_ohm(counts, CIRCUIT) == pytest.approx(r_fsr)


def test_resistance_uses_the_circuit_settings() -> None:
    circuit = FsrCircuit(fixed_resistor_ohm=3_300.0, supply_voltage_v=3.3, adc_steps=4096)
    assert resistance_ohm(2048.0, circuit) == pytest.approx(3_300.0)
    assert voltage_v(2048.0, circuit) == pytest.approx(1.65)


def test_resistance_does_not_depend_on_supply_voltage() -> None:
    low = FsrCircuit(supply_voltage_v=4.8)
    assert resistance_ohm(300.0, low) == resistance_ohm(300.0, CIRCUIT)


def test_resistance_unknown_when_not_pressed() -> None:
    assert math.isnan(resistance_ohm(0.0, CIRCUIT))
    assert math.isnan(resistance_ohm(-1.0, CIRCUIT))
    assert math.isnan(resistance_ohm(math.nan, CIRCUIT))


def test_resistance_is_large_but_finite_for_a_tiny_mean_count() -> None:
    # One reading of 1 among 50 zeros: a mean of 0.02 counts, about 512 MOhm.
    assert resistance_ohm(0.02, CIRCUIT) == pytest.approx(10_000.0 * (1024 / 0.02 - 1))


def test_make_sample() -> None:
    sample = make_sample(1.7e9, FsrReading(adc_counts=512.0, n_raw=50), CIRCUIT)
    assert sample.t == 1.7e9
    assert sample.adc_counts == 512.0
    assert sample.n_raw == 50
    assert sample.voltage_v == pytest.approx(2.5)
    assert sample.resistance_ohm == pytest.approx(10_000.0)
    assert sample.conductance_us == pytest.approx(100.0)


def test_make_sample_not_pressed() -> None:
    sample = make_sample(1.7e9, FsrReading(adc_counts=0.0, n_raw=50), CIRCUIT)
    assert sample.voltage_v == 0.0
    assert math.isnan(sample.resistance_ohm)
    assert sample.conductance_us == 0.0


def test_conductance_is_one_over_resistance() -> None:
    for counts in (1.0, 100.0, 512.0, 1000.0, 1023.0):
        expected = 1e6 / resistance_ohm(counts, CIRCUIT)
        assert conductance_us(counts, CIRCUIT) == pytest.approx(expected)


def test_conductance_zero_when_not_touched_and_nan_when_impossible() -> None:
    assert conductance_us(0.0, CIRCUIT) == 0.0
    assert math.isnan(conductance_us(1024.0, CIRCUIT))
    assert math.isnan(conductance_us(-1.0, CIRCUIT))
    assert math.isnan(conductance_us(math.nan, CIRCUIT))
