"""Tests for the pure GUI logic (no window is opened); ported from Pressure Monitor."""

import math
import queue
from pathlib import Path

import numpy as np
import pytest
from fake_control import FakeControl

from fsr_monitor.config import Config
from fsr_monitor.gui.app import (
    PLOTS,
    GuiState,
    apply_message,
    axis_settings,
    drain_queue,
    drop_old_markers,
    make_gui_state,
    place_marker,
    plot_height,
    plot_title,
    toggle_recording,
)
from fsr_monitor.gui.controls import (
    export_info,
    format_elapsed,
    format_or_dash,
    format_resistance,
    marker_button_label,
    panel_values,
    record_button_label,
    recording_info,
)
from fsr_monitor.gui.plots import (
    SliderState,
    format_duration,
    layout_marker_labels,
    marker_label_offset_x,
    max_back_s,
    min_max_decimate,
    on_slider_changed,
    plot_end,
    slider_value,
    visible_markers,
    visible_range,
)
from fsr_monitor.models import (
    AppMessage,
    DeviceStatus,
    ExportState,
    ExportStatus,
    RecorderStatus,
    RecordingState,
    Sample,
    StatusChanged,
)

NOW = 1_764_763_200.0  # a realistic Unix time
WINDOW = 300.0
IDLE = RecordingState(RecorderStatus.IDLE)
RECORDING = RecordingState(
    RecorderStatus.RECORDING, "C:/data/recording_2025-12-03_13-00-00.sqlite", NOW - 75, 1500
)


def sample(t: float, counts: float = 512.0) -> Sample:
    pressed = counts > 0
    return Sample(
        t=t,
        adc_counts=counts,
        n_raw=50,
        voltage_v=counts / 1024 * 5.0,
        resistance_ohm=10_000.0 * (1024 / counts - 1) if pressed else math.nan,
        conductance_us=1e6 * counts / ((1024 - counts) * 10_000.0),
    )


def new_state() -> GuiState:
    return make_gui_state(Config())


# --- GUI state ---------------------------------------------------------------------


def test_initial_state_uses_default_window() -> None:
    config = Config()
    state = make_gui_state(config)
    assert config.plots.windows_s[state.window_index] == 300
    assert len(state.history) == 0


def test_apply_messages() -> None:
    state = new_state()
    apply_message(state, StatusChanged(DeviceStatus.CONNECTED, NOW))
    apply_message(state, sample(NOW, counts=512.0))
    apply_message(state, RECORDING)
    assert state.status == DeviceStatus.CONNECTED
    assert list(state.history.t) == [NOW]
    assert list(state.history.values("voltage_v")) == [2.5]
    assert list(state.history.values("conductance_us")) == pytest.approx([100.0])
    assert state.latest == sample(NOW, counts=512.0)
    assert state.recording == RECORDING


def test_disconnect_breaks_the_plot_line() -> None:
    state = new_state()
    apply_message(state, sample(NOW))
    apply_message(state, StatusChanged(DeviceStatus.RECONNECTING, NOW + 1))
    assert math.isnan(state.history.values("voltage_v")[-1])
    assert math.isnan(state.history.values("conductance_us")[-1])


def test_not_pressed_is_zero_in_the_plots_not_a_gap() -> None:
    state = new_state()
    apply_message(state, sample(NOW, counts=0.0))
    assert list(state.history.values("voltage_v")) == [0.0]
    assert list(state.history.values("conductance_us")) == [0.0]


def test_drain_queue_applies_everything_without_blocking() -> None:
    q: queue.Queue[AppMessage] = queue.Queue()
    for i in range(5):
        q.put(sample(NOW + i))
    state = new_state()
    drain_queue(state, q)
    assert len(state.history) == 5
    assert q.empty()
    drain_queue(state, q)  # empty queue: returns immediately


def test_two_plots_with_independent_y_axes() -> None:
    state = new_state()
    assert [p.channel for p in PLOTS] == ["voltage_v", "conductance_us"]
    assert len({id(v) for v in state.views.values()}) == 2
    config = Config()
    assert axis_settings(config, "voltage_v") == config.plots.voltage_axis
    assert axis_settings(config, "conductance_us") == config.plots.conductance_axis


def test_plot_heights_fill_the_space_exactly() -> None:
    for n in (2, 3):
        height = plot_height(available=1000.0, n_plots=n, spacing=8.0)
        assert n * height + (n - 1) * 8.0 <= 1000.0
        assert n * height + (n - 1) * 8.0 > 990.0


def test_plot_titles() -> None:
    assert plot_title(PLOTS[0]) == "Voltage (V)###voltage_v"
    assert plot_title(PLOTS[1]) == "Conductance (µS)###conductance_us"


# --- left panel ------------------------------------------------------------------------


def test_format_resistance() -> None:
    assert format_resistance(None) == "-- kΩ"
    assert format_resistance(math.nan) == "-- kΩ"
    assert format_resistance(850.4) == "850 Ω"
    assert format_resistance(4_321.0) == "4.32 kΩ"
    assert format_resistance(11_560.0) == "11.6 kΩ"
    assert format_resistance(250_400.0) == "250 kΩ"
    assert format_resistance(2_345_000.0) == "2.35 MΩ"


def test_panel_values_when_connected_and_pressed() -> None:
    values = panel_values(sample(NOW, counts=512.0), DeviceStatus.CONNECTED)
    assert values.voltage == "2.500 V"
    assert values.raw == "raw 512.0 counts (50 readings)"
    assert values.resistance == "10.0 kΩ"
    assert values.resistance_note == ""
    assert values.conductance == "100.0 µS"


def test_panel_values_when_not_pressed() -> None:
    values = panel_values(sample(NOW, counts=0.0), DeviceStatus.CONNECTED)
    assert values.voltage == "0.000 V"
    assert values.resistance == "-- kΩ"
    assert values.resistance_note == "not pressed (open circuit)"
    assert values.conductance == "0.0 µS"


def test_panel_values_dashes_when_not_connected_or_no_data() -> None:
    for latest, status in (
        (None, DeviceStatus.CONNECTED),
        (sample(NOW), DeviceStatus.RECONNECTING),
        (sample(NOW, counts=0.0), DeviceStatus.STOPPED),
    ):
        values = panel_values(latest, status)
        assert values.voltage == "-- V"
        assert values.raw == "raw -- counts"
        assert values.resistance == "-- kΩ"
        assert values.resistance_note == ""  # unknown, not "not pressed"
        assert values.conductance == "-- µS"


# --- recording -----------------------------------------------------------------------


def test_record_button_starts_and_stops_at_the_click_time() -> None:
    state = new_state()
    control = FakeControl()
    assert record_button_label(state.recording) == "Start recording"
    toggle_recording(state, control, NOW)
    assert control.calls == [("start", NOW)]
    apply_message(state, RECORDING)  # the recorder reports that it started
    assert record_button_label(state.recording) == "Stop recording"
    toggle_recording(state, control, NOW + 10)
    assert control.calls[-1] == ("stop", NOW + 10)


def test_recording_state_message_enables_markers() -> None:
    state = new_state()
    control = FakeControl()
    apply_message(state, RECORDING)
    assert place_marker(state, control, NOW)
    apply_message(state, RecordingState(RecorderStatus.IDLE, RECORDING.sqlite_path, NOW, 9))
    assert not place_marker(state, control, NOW + 1)


def test_format_elapsed() -> None:
    assert format_elapsed(0) == "00:00:00"
    assert format_elapsed(75.9) == "00:01:15"
    assert format_elapsed(3 * 3600 + 5) == "03:00:05"
    assert format_elapsed(-1) == "00:00:00"


def test_recording_info_lines() -> None:
    assert recording_info(IDLE, NOW) == []
    assert recording_info(RECORDING, NOW) == [
        "Recording  00:01:15",
        "1500 samples written",
        "File: recording_2025-12-03_13-00-00.sqlite",
    ]
    done = RecordingState(RecorderStatus.IDLE, RECORDING.sqlite_path, NOW - 75, 1500)
    assert recording_info(done, NOW) == [
        "Recorded: recording_2025-12-03_13-00-00.sqlite",
        "1500 samples",
    ]
    failed = RecordingState(RecorderStatus.IDLE, RECORDING.sqlite_path, NOW, 20, "disk full")
    assert recording_info(failed, NOW) == []  # the error is shown in red instead


# --- Excel export ----------------------------------------------------------------------


def test_finished_recording_is_queued_for_export() -> None:
    state = new_state()
    apply_message(state, RECORDING)
    assert state.pending_exports == []
    done = RecordingState(RecorderStatus.IDLE, RECORDING.sqlite_path, NOW - 75, 1500)
    apply_message(state, done)
    assert state.pending_exports == [Path("C:/data/recording_2025-12-03_13-00-00.sqlite")]
    failed_start = RecordingState(RecorderStatus.IDLE, error="Could not start: disk full")
    apply_message(state, failed_start)
    assert len(state.pending_exports) == 1  # nothing to export


def test_export_info() -> None:
    sqlite = Path("C:/data/recording_2025-12-03_13-00-00.sqlite")
    xlsx = sqlite.with_suffix(".xlsx")
    assert export_info(None) is None
    assert export_info(ExportStatus(ExportState.RUNNING, sqlite, xlsx)) == (
        "Exporting to Excel...",
        False,
    )
    assert export_info(ExportStatus(ExportState.DONE, sqlite, xlsx)) == (
        "Saved: recording_2025-12-03_13-00-00.xlsx",
        False,
    )
    text, is_error = export_info(ExportStatus(ExportState.DONE, sqlite, xlsx, averaged=True)) or (
        "",
        True,
    )
    assert "one row per second" in text and not is_error
    assert export_info(ExportStatus(ExportState.FAILED, sqlite, xlsx, "disk full")) == (
        "Excel export failed: disk full",
        True,
    )


# --- markers ---------------------------------------------------------------------------


def test_marker_only_while_recording() -> None:
    state = new_state()
    control = FakeControl()
    assert place_marker(state, control, NOW) is False  # idle: nothing happens
    assert control.calls == [] and state.markers == [] and state.next_marker == 1


def test_markers_count_up_from_1() -> None:
    state = new_state()
    control = FakeControl()
    state.recording = RECORDING
    assert marker_button_label(state.next_marker) == "Marker 1"
    assert place_marker(state, control, NOW)
    assert place_marker(state, control, NOW + 5)
    assert control.calls == [("marker 1", NOW), ("marker 2", NOW + 5)]
    assert state.markers == [(NOW, 1), (NOW + 5, 2)]
    assert marker_button_label(state.next_marker) == "Marker 3"


def test_marker_numbers_continue_in_the_next_recording() -> None:
    """The counter starts at 1 when the program starts and counts on for the session."""
    state = new_state()
    control = FakeControl()
    state.recording = RECORDING
    place_marker(state, control, NOW)
    place_marker(state, control, NOW + 1)
    state.recording = IDLE
    state.recording = RECORDING
    place_marker(state, control, NOW + 61)
    assert control.calls[-1] == ("marker 3", NOW + 61)


def test_old_markers_are_dropped_with_the_history() -> None:
    state = new_state()
    state.markers = [(NOW - 7000, 1), (NOW - 100, 2)]
    drop_old_markers(state, NOW - 3600)
    assert state.markers == [(NOW - 100, 2)]


# --- slider, window selector, plotting, marker labels --------------------------------


def test_max_back_without_data_is_zero() -> None:
    assert max_back_s(NOW, None, WINDOW) == 0.0


def test_max_back_less_data_than_window_is_zero() -> None:
    assert max_back_s(NOW, NOW - 100, WINDOW) == 0.0


def test_max_back_with_one_hour_of_data() -> None:
    assert max_back_s(NOW, NOW - 3600, WINDOW) == pytest.approx(3300)


def test_live_slider_shows_zero_and_follows_now() -> None:
    state = SliderState(live=True)
    assert slider_value(state, NOW) == 0.0
    assert plot_end(state, NOW) == NOW
    assert plot_end(state, NOW + 10) == NOW + 10


def test_moving_slider_back_freezes_end() -> None:
    state = on_slider_changed(-120.0, NOW)
    assert not state.live
    assert plot_end(state, NOW) == NOW - 120
    # Time passes: the plot stays put and the "seconds back" number grows.
    assert plot_end(state, NOW + 30) == NOW - 120
    assert slider_value(state, NOW + 30) == pytest.approx(-150.0)


def test_slider_near_right_end_counts_as_live() -> None:
    assert on_slider_changed(-0.5, NOW).live
    assert on_slider_changed(0.0, NOW).live
    assert not on_slider_changed(-1.5, NOW).live


def test_visible_range() -> None:
    x = np.arange(0.0, 10.0)  # 0, 1, ..., 9
    assert visible_range(x, 2.5, 6.0) == (3, 6)
    assert visible_range(x, -5.0, 100.0) == (0, 10)
    assert visible_range(x, 20.0, 30.0) == (10, 10)  # nothing visible
    assert visible_range(np.array([], dtype=np.float64), 0.0, 1.0) == (0, 0)


def test_format_duration() -> None:
    assert format_duration(30) == "30 s"
    assert format_duration(90) == "1 min 30 s"
    assert format_duration(300) == "5 min"
    assert format_duration(3600) == "1 h"
    assert format_duration(5 * 3600) == "5 h"
    assert format_duration(2 * 3600 + 15 * 60 + 7) == "2 h 15 min"
    assert format_duration(-125.4) == "2 min 5 s"  # slider values are negative
    assert format_duration(0) == "0 s"


def test_window_options_cover_30_s_to_5_h() -> None:
    plots = Config().plots
    assert plots.windows_s[0] == 30
    assert plots.windows_s[-1] == 5 * 3600
    assert plots.history_s >= plots.windows_s[-1]


def test_decimate_leaves_small_data_unchanged() -> None:
    x = np.arange(10.0)
    xs, ys = min_max_decimate(x, x * 2, max_points=100)
    assert xs is x
    assert np.array_equal(ys, x * 2)


def test_decimate_limits_points_and_keeps_peaks() -> None:
    n = 360_000  # 5 h at 20 Hz
    x = np.arange(n, dtype=np.float64)
    y = np.sin(x / 1000.0)
    y[123_457] = 50.0  # a single-sample spike
    y[250_001] = -50.0
    xs, ys = min_max_decimate(x, y, max_points=4000)
    assert len(xs) <= 4002
    assert ys.max() == 50.0
    assert ys.min() == -50.0
    assert 123_457.0 in xs
    assert np.all(np.diff(xs) > 0)  # still in time order


def test_decimate_with_partial_last_bucket() -> None:
    x = np.arange(1001, dtype=np.float64)
    y = np.zeros(1001)
    y[-1] = 7.0  # the peak is in the leftover bucket
    xs, ys = min_max_decimate(x, y, max_points=100)
    assert ys[-1] == 7.0
    assert xs[-1] == 1000.0


def test_decimate_keeps_gaps_and_peaks_next_to_them() -> None:
    x = np.arange(10_000, dtype=np.float64)
    y = np.zeros(10_000)
    y[4000:6000] = np.nan  # device gone for a while: must stay a gap
    y[3999] = 9.0  # peak right before the gap
    y[100] = np.nan  # a single NaN between data: does not hide the bucket's values
    xs, ys = min_max_decimate(x, y, max_points=100)
    assert np.isnan(ys).any()
    assert np.nanmax(ys) == 9.0
    assert all(4000 <= xi < 6000 for xi in xs[np.isnan(ys)][1:])


def test_format_or_dash() -> None:
    assert format_or_dash(None, ".2f") == "--"
    assert format_or_dash(math.nan, ".2f") == "--"
    assert format_or_dash(1.23456, ".2f") == "1.23"


def test_visible_markers() -> None:
    markers = [(NOW - 400, 1), (NOW - 200, 2), (NOW, 3)]
    assert visible_markers(markers, NOW - 300, NOW) == [(NOW - 200, 2), (NOW, 3)]
    assert visible_markers(markers, NOW - 1000, NOW - 500) == []


def test_marker_label_goes_left_of_the_line_near_the_right_edge() -> None:
    # Plenty of room: label right of the line (positive offset).
    assert marker_label_offset_x(line_px=100, text_width=60, right_edge_px=1000) == 34
    # Line close to the right edge: label left of the line (negative offset).
    assert marker_label_offset_x(line_px=980, text_width=60, right_edge_px=1000) == -34


def test_marker_labels_far_apart_share_the_top_row() -> None:
    layout = layout_marker_labels([100, 400, 700], [60, 60, 60], right_edge_px=1000)
    assert [row for _, row in layout] == [0, 0, 0]


def test_marker_labels_close_together_move_down_a_row() -> None:
    # Lines 20 px apart, labels 60 px wide: they would overlap.
    layout = layout_marker_labels([100, 120, 140, 400], [60, 60, 60, 60], 1000)
    assert [row for _, row in layout] == [0, 1, 2, 0]


def test_marker_labels_near_the_right_edge_do_not_overlap() -> None:
    # Second label flips left of its line, onto the first label: it moves down.
    layout = layout_marker_labels([930, 980], [60, 60], right_edge_px=1000)
    assert layout[1][0] < 0  # left of its line
    assert layout[0][1] != layout[1][1]  # different rows
