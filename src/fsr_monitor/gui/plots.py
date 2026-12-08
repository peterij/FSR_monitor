"""Time slider, window selector, markers and time plots (layout of Pressure Monitor).

The math lives in small pure functions (tested in tests/test_plots.py);
`time_slider()`, `window_selector()`, `live_button()` and `time_plot()` only draw.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from imgui_bundle import imgui, implot

from fsr_monitor.gui.util import FloatArray, data_range, em
from fsr_monitor.models import marker_text

IntArray = npt.NDArray[np.intp]

LIVE_TOLERANCE_S = 1.0
"""A slider position within this many seconds of the right end counts as live."""

PLOT_LINE_WEIGHT_EM = 0.15
"""Thickness of the measurement line, in multiples of the font size (about 2 px on a
normal screen, 4 px at 200% scaling). implot's default of 1 px is hard to see."""
VOLTAGE_COLOR = imgui.ImVec4(0.30, 0.75, 1.00, 1.0)  # light blue
CONDUCTANCE_COLOR = imgui.ImVec4(0.45, 0.90, 0.35, 1.0)  # light green
"""Bright line colours that stand out on the dark background and differ from the
orange markers."""

WINDOW_SELECTOR_WIDTH_EM = 9.0
LIVE_BUTTON_WIDTH_EM = 4.0
"""Widths in multiples of the font size, so they scale on high-DPI screens."""


@dataclass(frozen=True)
class SliderState:
    live: bool = True
    end: float = 0.0
    """Frozen right edge of the plots (Unix time) while looking back; unused when live."""


def max_back_s(now: float, oldest: float | None, window_s: float) -> float:
    """How far (seconds) the right edge can be moved back so the window stays in the data."""
    if oldest is None:
        return 0.0
    return max(0.0, now - oldest - window_s)


def slider_value(state: SliderState, now: float) -> float:
    """Slider position in seconds relative to now (<= 0)."""
    return 0.0 if state.live else -(now - state.end)


def on_slider_changed(value: float, now: float) -> SliderState:
    return SliderState(live=value >= -LIVE_TOLERANCE_S, end=now + value)


def plot_end(state: SliderState, now: float) -> float:
    """Right edge of the plots: `now` when live, otherwise the frozen `end`."""
    return now if state.live else state.end


def visible_range(x: FloatArray, begin: float, end: float) -> tuple[int, int]:
    """Index range `[i0, i1)` of the sorted array `x` that falls within [begin, end]."""
    i0, i1 = np.searchsorted(x, [begin, end])
    return int(i0), int(i1)


def format_duration(seconds: float) -> str:
    """Readable duration: `30 s`, `1 min 30 s`, `5 min`, `2 h 15 min`.

    Seconds are left out once the duration is an hour or more.
    """
    total = round(abs(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    parts: list[str] = []
    if hours:
        parts.append(f"{hours} h")
    if minutes:
        parts.append(f"{minutes} min")
    if secs and not hours:
        parts.append(f"{secs} s")
    return " ".join(parts) or "0 s"


def min_max_decimate(
    x: FloatArray, y: FloatArray, max_points: int
) -> tuple[FloatArray, FloatArray]:
    """Reduce (x, y) to at most ~`max_points` points for drawing.

    The data is split into `max_points // 2` buckets; from each bucket the minimum
    and the maximum are kept, in time order. Unlike taking every n-th point, short
    peaks stay visible. NaN (a gap: device gone) is skipped when searching min/max; a
    bucket that is all NaN gives a NaN point, so the gap stays visible. Data that is
    already small enough is returned unchanged.
    """
    n = len(y)
    if n <= max_points:
        return x, y
    n_buckets = max(1, max_points // 2)
    k = -(-n // n_buckets)  # points per bucket (rounded up)
    m = n // k  # number of full buckets
    nan = np.isnan(y)
    for_min = np.where(nan, np.inf, y)  # NaN never wins; all-NaN bucket: index 0 (NaN)
    for_max = np.where(nan, -np.inf, y)
    base = np.arange(m) * k
    parts: list[IntArray] = [
        base + for_min[: m * k].reshape(m, k).argmin(axis=1),
        base + for_max[: m * k].reshape(m, k).argmax(axis=1),
    ]
    if m * k < n:  # leftover partial bucket at the end
        parts.append(
            np.array([m * k + for_min[m * k :].argmin(), m * k + for_max[m * k :].argmax()])
        )
    idx = np.unique(np.concatenate(parts))  # sorted = time order; drops duplicates
    return x[idx], y[idx]


# --- widgets ---------------------------------------------------------------------


def time_slider(
    state: SliderState, now: float, oldest: float | None, window_s: float
) -> SliderState:
    """Draw the history slider and return the (possibly new) slider state.

    The slider works in seconds relative to now, never in Unix timestamps:
    `slider_float` uses float32, which has ~2 minute precision at today's timestamps.
    """
    max_back = max_back_s(now, oldest, window_s)
    value = slider_value(state, now)
    # The format string is shown as the slider text; it contains no "%" placeholder,
    # so imgui shows it as is (e.g. "LIVE" or "2 h 15 min ago").
    label = "LIVE" if state.live else f"{format_duration(value)} ago"
    spacing = 2 * imgui.get_style().item_spacing.x
    imgui.set_next_item_width(-(em(WINDOW_SELECTOR_WIDTH_EM + LIVE_BUTTON_WIDTH_EM) + spacing))
    changed, value = imgui.slider_float("##history", value, -max_back, 0.0, label)
    if changed:
        state = on_slider_changed(value, now)
    return state


def window_selector(index: int, options_s: tuple[float, ...]) -> int:
    """Draw the window-width slider; returns the index of the chosen option."""
    imgui.set_next_item_width(em(WINDOW_SELECTOR_WIDTH_EM))
    _, index = imgui.slider_int(
        "##window",
        index,
        0,
        len(options_s) - 1,
        f"window {format_duration(options_s[index])}",
        imgui.SliderFlags_.no_input.value,
    )
    if imgui.is_item_hovered():
        imgui.set_tooltip("Visible time span of the plots")
    return index


def live_button(state: SliderState) -> SliderState:
    if imgui.button("Live", imgui.ImVec2(-1, 0)):
        return SliderState(live=True)
    return state


# --- markers -----------------------------------------------------------------------

MARKER_COLOR = imgui.ImVec4(1.0, 0.65, 0.0, 1.0)  # orange
MARKER_LABEL_GAP_PX = 4.0


def visible_markers(
    markers: Sequence[tuple[float, int]], begin: float, end: float
) -> list[tuple[float, int]]:
    """Markers within the visible time window [begin, end]."""
    return [m for m in markers if begin <= m[0] <= end]


def marker_label_offset_x(line_px: float, text_width: float, right_edge_px: float) -> float:
    """Horizontal offset for `plot_text` (which centres text on its point).

    The label goes right of the line; if it would stick out of the plot on the right
    (a fresh marker in live mode is close to the right edge), it goes left of it.
    """
    right_of_line = text_width / 2 + MARKER_LABEL_GAP_PX
    if line_px + MARKER_LABEL_GAP_PX + text_width > right_edge_px:
        return -right_of_line
    return right_of_line


def layout_marker_labels(
    line_pxs: Sequence[float], widths: Sequence[float], right_edge_px: float
) -> list[tuple[float, int]]:
    """Place marker labels so they do not overlap: (x offset, row) per label.

    Each label goes right of its line (left near the right edge, see
    `marker_label_offset_x`). Labels are placed from left to right; a label that
    would overlap one already placed in a row goes to the next row down.
    """
    order = sorted(range(len(line_pxs)), key=lambda i: line_pxs[i])
    row_ends: list[float] = []  # right edge (px) of the last label in each row
    result: list[tuple[float, int]] = [(0.0, 0)] * len(line_pxs)
    for i in order:
        offset = marker_label_offset_x(line_pxs[i], widths[i], right_edge_px)
        left = line_pxs[i] + offset - widths[i] / 2
        row = next(
            (r for r, end in enumerate(row_ends) if left >= end + MARKER_LABEL_GAP_PX),
            len(row_ends),
        )
        if row == len(row_ends):
            row_ends.append(0.0)
        row_ends[row] = left + widths[i]
        result[i] = (offset, row)
    return result


def draw_markers(markers: list[tuple[float, int]]) -> None:
    """Vertical lines with "marker N" at the top; call inside begin_plot/end_plot."""
    if not markers:
        return
    spec = implot.Spec()
    spec.line_color = MARKER_COLOR
    spec.line_weight = 1.5
    xs = np.array([t for t, _ in markers], dtype=np.float64)
    implot.plot_inf_lines("##markers", xs, spec)
    top = implot.get_plot_limits().y.max
    implot.push_style_color(implot.Col_.inlay_text.value, MARKER_COLOR)
    right_edge = implot.get_plot_pos().x + implot.get_plot_size().x
    texts = [marker_text(number) for _, number in markers]
    layout = layout_marker_labels(
        [implot.plot_to_pixels(t, top).x for t, _ in markers],
        [imgui.calc_text_size(text).x for text in texts],
        right_edge,
    )
    line_height = imgui.get_text_line_height_with_spacing()
    for (t, _), text, (offset_x, row) in zip(markers, texts, layout, strict=True):
        offset_y = imgui.get_font_size() + row * line_height  # plot_text centres on y
        implot.plot_text(text, t, top, imgui.ImVec2(offset_x, offset_y))
    implot.pop_style_color()


# --- plot --------------------------------------------------------------------------


def time_plot(
    title: str,
    x: FloatArray,
    y: FloatArray,
    y_label: str,
    height: float,
    end: float,
    window_s: float,
    y_range: tuple[float, float] | None,
    markers: Sequence[tuple[float, int]] = (),
    color: imgui.ImVec4 = VOLTAGE_COLOR,
) -> tuple[float, float] | None:
    """Plot y against Unix time x, showing the window `[end - window_s, end]`.

    `y_range`: fixed y-axis limits, or `None` to fit the visible data.
    Returns the (min, max) of the visible data, or `None` when nothing is visible.
    """
    begin = end - window_s
    i0, i1 = visible_range(x, begin, end)
    if not implot.begin_plot(title, imgui.ImVec2(-1, height), implot.Flags_.no_legend.value):
        return data_range(y[i0:i1])

    y_flags = implot.AxisFlags_.auto_fit.value if y_range is None else 0
    implot.setup_axes("", y_label, 0, y_flags)
    implot.setup_axis_scale(implot.ImAxis_.x1.value, implot.Scale_.time.value)
    implot.setup_axis_limits(implot.ImAxis_.x1.value, begin, end, imgui.Cond_.always.value)
    if y_range is not None:
        implot.setup_axis_limits(
            implot.ImAxis_.y1.value, y_range[0], y_range[1], imgui.Cond_.always.value
        )

    visible: tuple[float, float] | None = None
    if i1 > i0:
        # Two points (min and max) per pixel column is all the screen can show.
        max_points = 2 * max(1, int(implot.get_plot_size().x))
        xs, ys = min_max_decimate(x[i0:i1], y[i0:i1], max_points)
        spec = implot.Spec()
        spec.line_color = color
        spec.line_weight = max(1.0, em(PLOT_LINE_WEIGHT_EM))
        implot.plot_line(title, np.ascontiguousarray(xs), np.ascontiguousarray(ys), spec)
        visible = data_range(ys)  # min/max are preserved by the decimation
    draw_markers(visible_markers(markers, begin, end))
    implot.end_plot()
    return visible
