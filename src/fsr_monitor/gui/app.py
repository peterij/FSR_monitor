"""The GUI: state, message handling and the frame function (layout of Pressure Monitor).

imgui is *immediate mode*: `frame()` runs ~20-30 times per second and redraws the
whole window from `GuiState` every time. There are no callbacks: a button call simply
returns True in the frame it was clicked.

Only the GUI thread touches `GuiState`; data from the acquisition process arrives via
a queue, commands go back through `Control`.
"""

import math
import queue
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from imgui_bundle import (  # hello_imgui is compiled code with a stub only
    hello_imgui,  # pyright: ignore[reportMissingModuleSource]
    imgui,
    immapp,
    implot,
)

from fsr_monitor.config import APP_NAME, Config, YAxisSettings
from fsr_monitor.gui.close_guard import (
    CloseGuard,
    cancel_window_close,
    close_confirmation_popup,
    close_requested,
    on_close_request,
)
from fsr_monitor.gui.controls import PANEL_WIDTH_EM, controls_panel
from fsr_monitor.gui.history import SampleHistory
from fsr_monitor.gui.plots import (
    CONDUCTANCE_COLOR,
    VOLTAGE_COLOR,
    SliderState,
    live_button,
    plot_end,
    time_plot,
    time_slider,
    window_selector,
)
from fsr_monitor.gui.util import em, use_app_assets
from fsr_monitor.gui.y_axis import PlotView, y_axis_column
from fsr_monitor.models import (
    AppMessage,
    DeviceStatus,
    ExportStatus,
    RecorderStatus,
    RecordingState,
    Sample,
    StatusChanged,
    finished_recordings,
)


class MessageSource(Protocol):
    """queue.Queue (tests) and multiprocessing.Queue (the app) both fit."""

    def get_nowait(self) -> AppMessage: ...


class Control(Protocol):
    """Commands the GUI can send; `AcquisitionProcess` provides these."""

    def start_recording(self, t: float) -> None: ...

    def stop_recording(self, t: float) -> None: ...

    def place_marker(self, t: float, number: int) -> None: ...


class Exporter(Protocol):
    """Runs Excel exports in the background; `BackgroundExporter` provides these."""

    def submit(self, sqlite_path: Path) -> None: ...

    def latest(self) -> ExportStatus | None: ...


@dataclass(frozen=True)
class PlotChannel:
    """One of the stacked plots."""

    name: str  # plot title
    channel: str  # SampleHistory channel
    unit: str
    color: imgui.ImVec4


PLOTS = (
    PlotChannel("Voltage", "voltage_v", "V", VOLTAGE_COLOR),
    PlotChannel("Conductance", "conductance_us", "µS", CONDUCTANCE_COLOR),
)


@dataclass
class GuiState:
    history: SampleHistory
    window_index: int
    """Index into `config.plots.windows_s`."""
    latest: Sample | None = None
    status: DeviceStatus | None = None
    slider: SliderState = field(default_factory=SliderState)
    views: dict[str, PlotView] = field(
        default_factory=lambda: {p.channel: PlotView() for p in PLOTS}
    )
    """Y-axis settings per plot, independent of each other."""
    recording: RecordingState = field(default_factory=lambda: RecordingState(RecorderStatus.IDLE))
    """As last reported by the recorder (in the acquisition process)."""
    pending_exports: list[Path] = field(default_factory=list[Path])
    """Recordings that ended and still have to be handed to the exporter."""
    next_marker: int = 1
    """Number of the next marker; counts on for the whole session (starts at 1)."""
    markers: list[tuple[float, int]] = field(default_factory=list[tuple[float, int]])
    """(t, number) of placed markers, drawn as vertical lines in all plots."""


def make_gui_state(config: Config) -> GuiState:
    # 10% margin on top of the expected number of samples, in case the clock jitters.
    capacity = math.ceil(config.plots.history_s * config.acquisition.sample_rate_hz * 1.1) + 100
    return GuiState(
        history=SampleHistory(capacity),
        window_index=config.plots.windows_s.index(config.plots.default_window_s),
    )


def apply_message(state: GuiState, message: AppMessage) -> None:
    match message:
        case Sample():
            state.history.append(message)
            state.latest = message
        case StatusChanged(status=status, t=t):
            state.status = status
            if status != DeviceStatus.CONNECTED:
                state.history.append_gap(t)  # break the plot line
        case RecordingState():
            state.recording = message
            state.pending_exports.extend(finished_recordings([message]))


def is_recording(state: GuiState) -> bool:
    return state.recording.status == RecorderStatus.RECORDING


def toggle_recording(state: GuiState, control: Control, now: float) -> None:
    """Record button: start when idle, stop when recording (as last reported).

    `now` is the moment of the click; the recorder uses it as the exact start or end
    of the recording.
    """
    if is_recording(state):
        control.stop_recording(now)
    else:
        control.start_recording(now)


def place_marker(state: GuiState, control: Control, now: float) -> bool:
    """Marker button or M key: only while recording. Returns True if placed.

    `now` is the moment of the click; it is the marker's time in the recording.
    """
    if not is_recording(state):
        return False
    control.place_marker(now, state.next_marker)
    state.markers.append((now, state.next_marker))
    state.next_marker += 1
    return True


def drop_old_markers(state: GuiState, t_min: float) -> None:
    """Forget markers older than the plot history."""
    state.markers = [m for m in state.markers if m[0] >= t_min]


def drain_queue(state: GuiState, messages: MessageSource) -> None:
    """Apply every message that is waiting, without blocking."""
    while True:
        try:
            message = messages.get_nowait()
        except queue.Empty:  # multiprocessing.Queue raises queue.Empty too
            return
        apply_message(state, message)


def plot_title(plot: PlotChannel) -> str:
    """Title above a plot. Text after ### is the plot's id, so it stays the same when
    the text changes."""
    return f"{plot.name} ({plot.unit})###{plot.channel}"


def plot_height(available: float, n_plots: int, spacing: float) -> float:
    """Height of each of `n_plots` stacked plots so they fill `available` exactly
    (imgui puts `spacing` between rows; no scrollbar)."""
    return (available - (n_plots - 1) * spacing) / n_plots - 1


def axis_settings(config: Config, channel: str) -> YAxisSettings:
    return {
        "voltage_v": config.plots.voltage_axis,
        "conductance_us": config.plots.conductance_axis,
    }[channel]


def run_gui(
    config: Config,
    messages: MessageSource,
    control: Control,
    exporter: Exporter,
    wall_clock: Callable[[], float] = time.time,
    exit_after_s: float | None = None,
) -> None:
    """Open the window and run until it is closed (after confirmation).
    `exit_after_s`: close by itself (development screenshots and measurements)."""
    state = make_gui_state(config)
    guard = CloseGuard()
    started = time.perf_counter()

    def frame() -> None:
        now = wall_clock()
        # X button / Alt+F4: keep the window open and ask first.
        if close_requested() and on_close_request(guard):
            cancel_window_close()
        drain_queue(state, messages)
        for sqlite_path in state.pending_exports:  # a recording ended: export it
            exporter.submit(sqlite_path)
        state.pending_exports.clear()
        state.history.drop_before(now - config.plots.history_s)
        drop_old_markers(state, now - config.plots.history_s)

        # Left panel
        imgui.begin_child("controls", imgui.ImVec2(em(PANEL_WIDTH_EM), 0))
        actions = controls_panel(
            state.status,
            state.latest,
            state.recording,
            exporter.latest(),
            state.next_marker,
            now,
        )
        if actions.toggle_recording:
            toggle_recording(state, control, now)
        # Marker: button, or the M key (not while typing in a text field, and not
        # while the close popup is open).
        m_key = (
            imgui.is_key_pressed(imgui.Key.m, False)
            and not imgui.get_io().want_text_input
            and not guard.asking
        )
        if actions.marker or m_key:
            place_marker(state, control, now)
        imgui.end_child()

        imgui.same_line()

        # Right panel: [history slider][window selector][Live], then the plots
        imgui.begin_child("plots")
        windows = config.plots.windows_s
        window_s = windows[state.window_index]
        state.slider = time_slider(state.slider, now, state.history.oldest, window_s)
        imgui.same_line()
        state.window_index = window_selector(state.window_index, windows)
        window_s = windows[state.window_index]
        imgui.same_line()
        state.slider = live_button(state.slider)
        end = plot_end(state.slider, now)

        style = implot.get_style()
        style.use_local_time = True
        style.use24_hour_clock = True
        style.use_iso8601 = True  # dates as 2026-12-07, not 12/7/26
        # Auto y-axis: 5% room above and below the data, so peaks do not touch the frame.
        style.fit_padding = imgui.ImVec2(0.0, 0.05)

        # Each plot: its own y-axis column on the left, then the plot.
        h = state.history
        height = plot_height(
            imgui.get_content_region_avail().y, len(PLOTS), imgui.get_style().item_spacing.y
        )
        for plot in PLOTS:
            view = state.views[plot.channel]
            imgui.push_id(plot.channel)
            y_axis_column(view, axis_settings(config, plot.channel), height)
            imgui.same_line()
            view.data_range = time_plot(
                plot_title(plot),
                h.t,
                h.values(plot.channel),
                plot.unit,
                height,
                end,
                window_s,
                view.y_range,
                state.markers,
                plot.color,
            )
            imgui.pop_id()
        imgui.end_child()

        close_confirmation_popup(guard, is_recording(state))

        if exit_after_s is not None and time.perf_counter() - started > exit_after_s:
            guard.confirmed = True  # development: close without asking
            hello_imgui.get_runner_params().app_shall_exit = True

    use_app_assets()  # window/taskbar icon: assets/app_settings/icon.png
    immapp.run(
        frame,
        window_title=APP_NAME,
        window_size=(1200, 700),
        # Redraw rate 3 s after the last mouse/keyboard input ("idling"). 30 gives ~21
        # even frames/s on Windows (timer steps of ~15.6 ms): about one new 20 Hz sample
        # per frame, smooth scrolling. 10 made the plot stutter (Pressure Monitor).
        fps_idle=30,
        with_implot=True,
    )
