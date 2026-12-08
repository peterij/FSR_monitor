"""The GUI: state, message handling and the frame function (layout of Pressure Monitor).

imgui is *immediate mode*: `frame()` runs ~20-30 times per second and redraws the
whole window from `GuiState` every time. There are no callbacks: a button call simply
returns True in the frame it was clicked.

Only the GUI thread touches `GuiState`; data from the acquisition process arrives via
a queue. Recording, markers and the close confirmation are added in step 6.
"""

import math
import queue
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from imgui_bundle import (  # hello_imgui is compiled code with a stub only
    hello_imgui,  # pyright: ignore[reportMissingModuleSource]
    imgui,
    immapp,
    implot,
)

from fsr_monitor.config import APP_NAME, Config, YAxisSettings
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
from fsr_monitor.models import AppMessage, DeviceStatus, Sample, StatusChanged


class MessageSource(Protocol):
    """queue.Queue (tests) and multiprocessing.Queue (the app) both fit."""

    def get_nowait(self) -> AppMessage: ...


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
        case _:
            pass  # recording states: step 6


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
    wall_clock: Callable[[], float] = time.time,
    exit_after_s: float | None = None,
) -> None:
    """Open the window and run until it is closed.
    `exit_after_s`: close by itself (development screenshots and measurements)."""
    state = make_gui_state(config)
    started = time.perf_counter()

    def frame() -> None:
        now = wall_clock()
        drain_queue(state, messages)
        state.history.drop_before(now - config.plots.history_s)

        # Left panel
        imgui.begin_child("controls", imgui.ImVec2(em(PANEL_WIDTH_EM), 0))
        controls_panel(state.status, state.latest)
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
                color=plot.color,
            )
            imgui.pop_id()
        imgui.end_child()

        if exit_after_s is not None and time.perf_counter() - started > exit_after_s:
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
