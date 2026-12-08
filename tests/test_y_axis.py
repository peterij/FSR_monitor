"""Tests for the y-axis column logic (no window is opened); ported from pressure_monitor."""

import numpy as np
import pytest

from fsr_monitor.calibration import conductance_us
from fsr_monitor.config import Config, YAxisSettings
from fsr_monitor.gui.app import make_gui_state
from fsr_monitor.gui.util import data_range
from fsr_monitor.gui.y_axis import (
    PlotView,
    displayed_range,
    drag_handle,
    pick_handle,
    pixel_to_value,
    round_to_step,
    set_auto,
    value_to_pixel,
)

AXIS = YAxisSettings((-100.0, 500.0), step=1.0, min_span=1.0, fmt=".0f")
LIMITS = AXIS.limits
TOP, BOTTOM = 100.0, 700.0  # 600 px tall slider: 1 px per unit


# --- auto / manual -----------------------------------------------------------------


def test_plot_view_defaults_to_auto() -> None:
    view = PlotView()
    assert view.auto
    assert view.y_range is None


def test_each_plot_has_independent_view() -> None:
    state = make_gui_state(Config())
    set_auto(state.views["voltage_v"], False, AXIS)
    assert not state.views["voltage_v"].auto
    assert state.views["conductance_us"].auto


def test_data_range() -> None:
    assert data_range(np.array([3.0, -1.0, 7.5])) == (-1.0, 7.5)
    assert data_range(np.array([], dtype=np.float64)) is None
    assert data_range(np.array([np.nan, 2.0, np.nan])) == (2.0, 2.0)  # gaps ignored
    assert data_range(np.array([np.nan])) is None  # uncalibrated force


def test_switch_to_manual_starts_at_visible_range_with_margin() -> None:
    view = PlotView(data_range=(80.3, 119.6))
    set_auto(view, False, AXIS)
    assert not view.auto
    # 5% margin of the ~39 unit span, rounded outwards to whole units.
    assert view.y_range == (78.0, 122.0)


def test_switch_to_manual_rounds_to_the_axis_step() -> None:
    voltage = Config().plots.voltage_axis  # step 0.01 V
    view = PlotView(data_range=(0.213, 3.087))
    set_auto(view, False, voltage)
    assert view.y_range is not None
    lo, hi = view.y_range
    assert lo == pytest.approx(0.06)  # 0.213 - 5 % of the span, rounded down
    assert hi == pytest.approx(3.24)


def test_switch_to_manual_is_clamped_to_slider_limits() -> None:
    view = PlotView(data_range=(-150.0, 600.0))
    set_auto(view, False, AXIS)
    assert view.y_range == LIMITS


def test_switch_to_manual_without_data_keeps_previous_range() -> None:
    view = PlotView(y_min=10.0, y_max=20.0)
    set_auto(view, False, AXIS)
    assert view.y_range == (10.0, 20.0)


def test_switch_back_to_auto() -> None:
    view = PlotView(data_range=(80.0, 120.0))
    set_auto(view, False, AXIS)
    set_auto(view, True, AXIS)
    assert view.y_range is None


def test_flat_signal_gets_minimum_span() -> None:
    view = PlotView(data_range=(50.0, 50.0))
    set_auto(view, False, AXIS)
    assert view.y_range is not None
    lo, hi = view.y_range
    assert lo < 50.0 < hi


def test_flat_signal_at_the_top_limit_keeps_minimum_span() -> None:
    view = PlotView(data_range=(500.0, 500.0))
    set_auto(view, False, AXIS)
    assert view.y_range is not None
    lo, hi = view.y_range
    assert hi - lo >= AXIS.min_span
    assert hi <= LIMITS[1]


def test_displayed_range_shows_data_while_auto() -> None:
    view = PlotView(y_min=0.0, y_max=200.0, data_range=(40.0, 58.0))
    assert displayed_range(view, LIMITS) == (40.0, 58.0)
    view.data_range = (-300.0, 58.0)  # outside the slider: clamped
    assert displayed_range(view, LIMITS) == (-100.0, 58.0)
    set_auto(view, False, AXIS)
    view.y_min, view.y_max = 0.0, 300.0
    assert displayed_range(view, LIMITS) == (0.0, 300.0)


# --- slider geometry -----------------------------------------------------------------


def test_value_to_pixel_high_values_are_at_the_top() -> None:
    assert value_to_pixel(500.0, LIMITS, TOP, BOTTOM) == TOP
    assert value_to_pixel(-100.0, LIMITS, TOP, BOTTOM) == BOTTOM
    assert value_to_pixel(200.0, LIMITS, TOP, BOTTOM) == pytest.approx(400.0)
    assert value_to_pixel(9999.0, LIMITS, TOP, BOTTOM) == TOP  # clamped


def test_pixel_to_value_is_inverse_and_clamped() -> None:
    for v in (-100.0, 0.0, 123.0, 500.0):
        y = value_to_pixel(v, LIMITS, TOP, BOTTOM)
        assert pixel_to_value(y, LIMITS, TOP, BOTTOM) == pytest.approx(v)
    assert pixel_to_value(0.0, LIMITS, TOP, BOTTOM) == 500.0  # mouse above the slider
    assert pixel_to_value(900.0, LIMITS, TOP, BOTTOM) == -100.0  # mouse below


def test_round_to_step() -> None:
    assert round_to_step(0.1234, 0.01) == pytest.approx(0.12)
    assert round_to_step(101_324.0, 10.0) == pytest.approx(101_320.0)


# --- dragging --------------------------------------------------------------------------


def test_pick_handle_nearest() -> None:
    assert pick_handle(90.0, 0.0, 100.0) == "max"
    assert pick_handle(10.0, 0.0, 100.0) == "min"
    assert pick_handle(150.0, 0.0, 100.0) == "max"  # above both
    assert pick_handle(-50.0, 0.0, 100.0) == "min"  # below both


def test_pick_handle_when_handles_overlap() -> None:
    # Handles 1 unit apart: clicking above grabs max, below grabs min.
    assert pick_handle(60.0, 50.0, 51.0) == "max"
    assert pick_handle(40.0, 50.0, 51.0) == "min"


def test_drag_min_handle() -> None:
    assert drag_handle("min", 20.0, 0.0, 100.0, LIMITS, 1.0) == (20.0, 100.0)


def test_drag_max_handle() -> None:
    assert drag_handle("max", 300.0, 0.0, 100.0, LIMITS, 1.0) == (0.0, 300.0)


def test_drag_min_past_max_stops_below_it() -> None:
    assert drag_handle("min", 150.0, 0.0, 100.0, LIMITS, 1.0) == (99.0, 100.0)


def test_drag_max_below_min_stops_above_it() -> None:
    assert drag_handle("max", -20.0, 50.0, 100.0, LIMITS, 1.0) == (50.0, 51.0)


def test_drag_is_clamped_to_limits() -> None:
    assert drag_handle("max", 900.0, 0.0, 100.0, LIMITS, 1.0) == (0.0, 500.0)
    assert drag_handle("min", -900.0, 0.0, 100.0, LIMITS, 1.0) == (-100.0, 100.0)


# --- the app's own axes ------------------------------------------------------------------


def test_voltage_axis_covers_the_whole_adc_range() -> None:
    lo, hi = Config().plots.voltage_axis.limits
    assert lo <= 0 and hi >= 5.0


def test_conductance_axis_covers_everything_the_device_can_report() -> None:
    config = Config()
    lo, hi = config.plots.conductance_axis.limits
    highest = conductance_us(config.circuit.max_count, config.circuit)
    assert lo <= 0 and hi >= highest


def test_invalid_axis_settings_raise() -> None:
    with pytest.raises(ValueError):
        YAxisSettings((1.0, 0.0), step=0.1, min_span=0.1, fmt=".1f")
    with pytest.raises(ValueError):
        YAxisSettings((0.0, 1.0), step=0.0, min_span=0.1, fmt=".1f")
    with pytest.raises(ValueError):
        YAxisSettings((0.0, 1.0), step=0.1, min_span=2.0, fmt=".1f")
