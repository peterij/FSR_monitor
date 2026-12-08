import math

import numpy as np
import pytest

from fsr_monitor.gui.history import SampleHistory
from fsr_monitor.models import Sample


def sample(t: float, value: float = 1.0) -> Sample:
    return Sample(
        t=t,
        adc_counts=value,
        n_raw=50,
        voltage_v=value,
        resistance_ohm=math.nan,
        conductance_us=value,
    )


def test_empty() -> None:
    history = SampleHistory(capacity=5)
    assert len(history) == 0
    assert len(history.t) == 0


def test_append_and_read_back() -> None:
    history = SampleHistory(capacity=5)
    for i in range(3):
        history.append(sample(float(i), value=10.0 * i))
    assert list(history.t) == [0.0, 1.0, 2.0]
    assert list(history.values("voltage_v")) == [0.0, 10.0, 20.0]
    assert list(history.values("conductance_us")) == [0.0, 10.0, 20.0]


def test_keeps_newest_capacity_samples_in_order_after_many_compactions() -> None:
    history = SampleHistory(capacity=5)
    for i in range(23):
        history.append(sample(float(i), value=float(i)))
    assert list(history.t) == [18.0, 19.0, 20.0, 21.0, 22.0]
    assert list(history.values("voltage_v")) == [18.0, 19.0, 20.0, 21.0, 22.0]
    assert np.all(np.diff(history.t) > 0)


def test_gap_is_one_nan_row() -> None:
    history = SampleHistory(capacity=10)
    history.append_gap(0.5)  # nothing to break yet: ignored
    history.append(sample(1.0))
    history.append_gap(1.5)
    history.append_gap(1.6)  # second gap in a row: ignored
    history.append(sample(5.0))
    assert list(history.t) == [1.0, 1.5, 5.0]
    assert math.isnan(history.values("conductance_us")[1])


def test_out_of_order_sample_is_ignored() -> None:
    history = SampleHistory(capacity=10)
    history.append(sample(2.0))
    history.append(sample(1.0))
    assert list(history.t) == [2.0]


def test_clear() -> None:
    history = SampleHistory(capacity=3)
    history.append(sample(1.0))
    history.clear()
    assert len(history) == 0


def test_invalid_capacity() -> None:
    with pytest.raises(ValueError):
        SampleHistory(capacity=0)


def test_oldest_and_drop_before() -> None:
    history = SampleHistory(capacity=10)
    assert history.oldest is None
    for i in range(5):
        history.append(sample(float(i)))
    assert history.oldest == 0.0
    history.drop_before(2.5)
    assert list(history.t) == [3.0, 4.0]
    assert history.oldest == 3.0
