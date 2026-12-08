"""Y-axis control per plot: an "Auto" checkbox and a vertical range slider
(copied from pressure_monitor; units, step and limits per plot in YAxisSettings).

The column sits to the left of each plot::

    [x] Auto
       0.40       <- max value
       ┌─┐
      ═╪═╪═       <- max handle
       │█│        <- band between the handles
      ═╪═╪═       <- min handle
       └─┘
       -0.05      <- min value

imgui has no slider with two handles, so `range_slider()` is a small custom widget:
an invisible button reserves the area and handles the mouse, and the track, band and
handles are drawn with the window's draw list. All math (value <-> pixel, which handle
to grab, keeping min below max) is in pure functions above it.
"""

import math
from dataclasses import dataclass
from typing import Literal

from imgui_bundle import imgui

from fsr_monitor.config import YAxisSettings
from fsr_monitor.gui.util import em

Handle = Literal["min", "max"]

COLUMN_WIDTH_EM = 4.2
TRACK_WIDTH_EM = 0.5
HANDLE_WIDTH_EM = 1.8
HANDLE_HEIGHT_EM = 0.45


@dataclass
class PlotView:
    """Y-axis settings of one plot. Each plot has its own (GUI thread only)."""

    auto: bool = True
    """True: fit the y-axis to the visible data. False: use y_min/y_max."""
    y_min: float = 0.0
    y_max: float = 1.0
    data_range: tuple[float, float] | None = None
    """(min, max) of the data visible in the previous frame. Shown while auto, and the
    starting point of the manual range, so the plot does not jump."""
    dragging: Handle | None = None
    """Handle being dragged with the mouse, if any."""

    @property
    def y_range(self) -> tuple[float, float] | None:
        """Fixed y-limits for the plot, or None for automatic."""
        return None if self.auto else (self.y_min, self.y_max)


# --- pure functions ------------------------------------------------------------------


def clamp(value: float, limits: tuple[float, float]) -> float:
    return min(max(value, limits[0]), limits[1])


def round_to_step(value: float, step: float) -> float:
    return round(value / step) * step


def set_auto(view: PlotView, auto: bool, axis: YAxisSettings) -> None:
    """Switch between automatic and manual y-range.

    Switching to manual starts from the visible data range plus 5% margin (like the
    automatic fit), rounded outwards to the axis step and clamped to the slider limits.
    """
    view.auto = auto
    view.dragging = None
    if auto or view.data_range is None:
        return
    lo, hi = view.data_range
    margin = max(0.05 * (hi - lo), axis.min_span / 2)
    lo = clamp(math.floor((lo - margin) / axis.step) * axis.step, axis.limits)
    hi = clamp(math.ceil((hi + margin) / axis.step) * axis.step, axis.limits)
    if hi - lo < axis.min_span:
        if lo + axis.min_span <= axis.limits[1]:
            hi = lo + axis.min_span
        else:
            lo = hi - axis.min_span
    view.y_min, view.y_max = lo, hi


def displayed_range(view: PlotView, limits: tuple[float, float]) -> tuple[float, float]:
    """What the slider shows: the visible data range while auto, else the manual range."""
    if view.auto and view.data_range is not None:
        return clamp(view.data_range[0], limits), clamp(view.data_range[1], limits)
    return view.y_min, view.y_max


def value_to_pixel(value: float, limits: tuple[float, float], top: float, bottom: float) -> float:
    """Screen y of a value on the vertical slider (higher values are higher up)."""
    frac = (clamp(value, limits) - limits[0]) / (limits[1] - limits[0])
    return bottom - frac * (bottom - top)


def pixel_to_value(y: float, limits: tuple[float, float], top: float, bottom: float) -> float:
    """Value at screen y on the vertical slider, clamped to the limits."""
    frac = (bottom - y) / (bottom - top)
    return clamp(limits[0] + frac * (limits[1] - limits[0]), limits)


def pick_handle(value: float, y_min: float, y_max: float) -> Handle:
    """The handle to drag when the user clicks at `value`: the nearest one."""
    if value >= y_max:
        return "max"
    if value <= y_min:
        return "min"
    return "max" if (y_max - value) < (value - y_min) else "min"


def drag_handle(
    handle: Handle,
    value: float,
    y_min: float,
    y_max: float,
    limits: tuple[float, float],
    min_span: float,
) -> tuple[float, float]:
    """New (y_min, y_max) after moving one handle to `value`.

    The dragged handle stops `min_span` before the other one; the other one stays put.
    """
    value = clamp(value, limits)
    if handle == "min":
        return min(value, y_max - min_span), y_max
    return y_min, max(value, y_min + min_span)


# --- widgets -------------------------------------------------------------------------


def _centered_text(text: str, width: float) -> None:
    offset = (width - imgui.calc_text_size(text).x) / 2
    imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + max(0.0, offset))
    imgui.text(text)


def y_axis_column(view: PlotView, axis: YAxisSettings, height: float) -> None:
    """Draw the column left of a plot, `height` pixels tall, and update `view`.

    Call between `imgui.push_id()` / `pop_id()` so the plots' widgets differ.
    """
    width = em(COLUMN_WIDTH_EM)
    imgui.begin_group()

    changed, auto = imgui.checkbox("Auto", view.auto)
    if changed:
        set_auto(view, auto, axis)
    if imgui.is_item_hovered():
        imgui.set_tooltip("On: fit the y-axis to the visible data.\nOff: drag the handles.")

    lo, hi = displayed_range(view, axis.limits)
    _centered_text(format(hi, axis.fmt), width)
    used = imgui.get_frame_height_with_spacing() + 2 * imgui.get_text_line_height_with_spacing()
    slider_h = max(em(3), height - used - imgui.get_style().item_spacing.y)
    imgui.begin_disabled(view.auto)
    range_slider(view, axis, width, slider_h, lo, hi)
    imgui.end_disabled()
    _centered_text(format(lo, axis.fmt), width)

    imgui.end_group()


def range_slider(
    view: PlotView,
    axis: YAxisSettings,
    width: float,
    height: float,
    lo: float,
    hi: float,
) -> None:
    """Vertical slider with two handles (min and max)."""
    limits = axis.limits
    pos = imgui.get_cursor_screen_pos()
    imgui.invisible_button("##y_range", imgui.ImVec2(width, height))
    hovered = imgui.is_item_hovered()

    # Handle centres stay inside the track, so they never stick out at the ends.
    handle_h = em(HANDLE_HEIGHT_EM)
    top = pos.y + handle_h / 2
    bottom = pos.y + height - handle_h / 2

    # Mouse interaction (disabled items never become active, so this is skipped in auto).
    if imgui.is_item_activated():
        clicked = pixel_to_value(imgui.get_mouse_pos().y, limits, top, bottom)
        view.dragging = pick_handle(clicked, view.y_min, view.y_max)
    if imgui.is_item_active() and view.dragging is not None:
        value = round_to_step(
            pixel_to_value(imgui.get_mouse_pos().y, limits, top, bottom), axis.step
        )
        view.y_min, view.y_max = drag_handle(
            view.dragging, value, view.y_min, view.y_max, limits, axis.min_span
        )
        lo, hi = view.y_min, view.y_max
    else:
        view.dragging = None

    if hovered and not view.auto:
        imgui.set_tooltip(f"{lo:{axis.fmt}} to {hi:{axis.fmt}}\nDrag a handle to change")

    # Drawing
    draw = imgui.get_window_draw_list()
    cx = pos.x + width / 2
    track_w = em(TRACK_WIDTH_EM)
    handle_w = em(HANDLE_WIDTH_EM)
    track_min = imgui.ImVec2(cx - track_w / 2, pos.y)
    track_max = imgui.ImVec2(cx + track_w / 2, pos.y + height)
    # Track: subtle background with a border.
    track_col = imgui.Col_.frame_bg_hovered if hovered else imgui.Col_.frame_bg
    draw.add_rect_filled(track_min, track_max, imgui.get_color_u32(track_col.value), track_w / 2)
    draw.add_rect(track_min, track_max, imgui.get_color_u32(imgui.Col_.border.value), track_w / 2)
    # Band between the handles: the chosen range, highlighted.
    y_lo = value_to_pixel(lo, limits, top, bottom)
    y_hi = value_to_pixel(hi, limits, top, bottom)
    draw.add_rect_filled(
        imgui.ImVec2(cx - track_w / 2, y_hi),
        imgui.ImVec2(cx + track_w / 2, y_lo),
        imgui.get_color_u32(imgui.Col_.slider_grab_active.value),
    )
    # Handles: light, brighter while dragged.
    for name, y in (("min", y_lo), ("max", y_hi)):
        alpha = 1.0 if view.dragging == name else 0.75
        draw.add_rect_filled(
            imgui.ImVec2(cx - handle_w / 2, y - handle_h / 2),
            imgui.ImVec2(cx + handle_w / 2, y + handle_h / 2),
            imgui.get_color_u32(imgui.Col_.text.value, alpha),
            imgui.get_style().grab_rounding,
        )
