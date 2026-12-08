"""Left panel: device status, current values, Record and Marker buttons, recording
and Excel export status (layout of Pressure Monitor)."""

import math
from dataclasses import dataclass
from pathlib import Path

from imgui_bundle import imgui

from fsr_monitor.models import (
    DeviceStatus,
    ExportState,
    ExportStatus,
    RecorderStatus,
    RecordingState,
    Sample,
)

STATUS_TEXT = {
    None: "Connecting...",
    DeviceStatus.CONNECTING: "Connecting...",
    DeviceStatus.CONNECTED: "Connected",
    DeviceStatus.RECONNECTING: "Reconnecting...",
    DeviceStatus.STOPPED: "Stopped",
}
GREEN = imgui.ImVec4(0.3, 0.85, 0.3, 1.0)
ORANGE = imgui.ImVec4(1.0, 0.65, 0.0, 1.0)
RED = imgui.ImVec4(0.9, 0.3, 0.3, 1.0)
GREY = imgui.ImVec4(0.6, 0.6, 0.6, 1.0)
RECORD_BUTTON_RED = imgui.ImVec4(0.75, 0.15, 0.15, 1.0)
RECORD_BUTTON_RED_HOVERED = imgui.ImVec4(0.85, 0.25, 0.25, 1.0)
RECORD_BUTTON_RED_ACTIVE = imgui.ImVec4(0.65, 0.1, 0.1, 1.0)
STATUS_COLOR = {
    None: GREY,
    DeviceStatus.CONNECTING: GREY,
    DeviceStatus.CONNECTED: GREEN,
    DeviceStatus.RECONNECTING: ORANGE,
    DeviceStatus.STOPPED: RED,
}

PANEL_WIDTH_EM = 18.0
"""Width of the left panel in multiples of the font size (~270 px on a normal screen,
twice that on a 200% high-DPI screen, so the text fits either way)."""


@dataclass(frozen=True)
class PanelActions:
    """What the user clicked in this frame."""

    toggle_recording: bool = False
    marker: bool = False


@dataclass(frozen=True)
class PanelValues:
    """Display strings for the left panel."""

    voltage: str
    raw: str
    resistance: str
    resistance_note: str  # why the resistance is unknown, or ""
    conductance: str


# --- pure functions ------------------------------------------------------------------


def format_or_dash(value: float | None, fmt: str) -> str:
    """Format a number, or return `--` when there is no value (None or NaN)."""
    return "--" if value is None or math.isnan(value) else format(value, fmt)


def format_resistance(ohm: float | None) -> str:
    """A resistance with a readable unit (Ω, kΩ, MΩ) and about 3 significant digits."""
    if ohm is None or math.isnan(ohm):
        return "-- kΩ"
    if ohm < 1e3:
        return f"{ohm:.0f} Ω"
    if ohm < 1e4:
        return f"{ohm / 1e3:.2f} kΩ"
    if ohm < 1e5:
        return f"{ohm / 1e3:.1f} kΩ"
    if ohm < 1e6:
        return f"{ohm / 1e3:.0f} kΩ"
    return f"{ohm / 1e6:.2f} MΩ"


def panel_values(latest: Sample | None, status: DeviceStatus | None) -> PanelValues:
    """Display strings for the current values.

    Shows `--` when there is no data or the device is not connected, so an old
    value is never mistaken for a live one.
    """
    s = latest if status == DeviceStatus.CONNECTED else None
    not_pressed = s is not None and math.isnan(s.resistance_ohm) and s.adc_counts == 0
    raw = "raw -- counts" if s is None else f"raw {s.adc_counts:.1f} counts ({s.n_raw} readings)"
    return PanelValues(
        voltage=format_or_dash(None if s is None else s.voltage_v, ".3f") + " V",
        raw=raw,
        resistance=format_resistance(None if s is None else s.resistance_ohm),
        resistance_note="not pressed (open circuit)" if not_pressed else "",
        conductance=format_or_dash(None if s is None else s.conductance_us, ".1f") + " µS",
    )


def format_elapsed(seconds: float) -> str:
    """Elapsed recording time as hh:mm:ss."""
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def record_button_label(state: RecordingState) -> str:
    return "Stop recording" if state.status == RecorderStatus.RECORDING else "Start recording"


def recording_info(state: RecordingState, now: float) -> list[str]:
    """Lines shown under the Record button (without the error, which is shown in red)."""
    name = Path(state.sqlite_path).name if state.sqlite_path else None
    if state.status == RecorderStatus.RECORDING:
        elapsed = now - state.start_t if state.start_t is not None else 0.0
        return [
            f"Recording  {format_elapsed(elapsed)}",
            f"{state.n_samples} samples written",
            f"File: {name}",
        ]
    if name is not None and state.error is None:
        return [f"Recorded: {name}", f"{state.n_samples} samples"]
    return []


def export_info(status: ExportStatus | None) -> tuple[str, bool] | None:
    """(text, is_error) for the Excel export of the last recording, or None."""
    if status is None:
        return None
    match status.state:
        case ExportState.RUNNING:
            return "Exporting to Excel...", False
        case ExportState.DONE:
            note = " (one row per second; all samples are in the .sqlite file)"
            return f"Saved: {status.xlsx_path.name}" + (note if status.averaged else ""), False
        case ExportState.FAILED:
            return f"Excel export failed: {status.error}", True


def marker_button_label(next_marker: int) -> str:
    return f"Marker {next_marker}"


# --- widget ----------------------------------------------------------------------------


def controls_panel(
    status: DeviceStatus | None,
    latest: Sample | None,
    recording: RecordingState,
    export: ExportStatus | None,
    next_marker: int,
    now: float,
) -> PanelActions:
    """Draw the left panel and return what was clicked."""
    imgui.text("Device:")
    imgui.same_line()
    imgui.text_colored(STATUS_COLOR[status], STATUS_TEXT[status])
    imgui.spacing()

    values = panel_values(latest, status)
    imgui.text("Voltage")
    imgui.text(f"  {values.voltage}")
    imgui.text_disabled(f"  {values.raw}")
    imgui.spacing()
    imgui.text("Resistance")
    imgui.text(f"  {values.resistance}")
    if values.resistance_note:
        imgui.text_disabled(f"  {values.resistance_note}")
    imgui.spacing()
    imgui.text("Conductance (1/R)")
    imgui.text(f"  {values.conductance}")
    imgui.spacing()

    imgui.separator()
    imgui.spacing()

    is_recording = recording.status == RecorderStatus.RECORDING
    if is_recording:
        imgui.push_style_color(imgui.Col_.button, RECORD_BUTTON_RED)
        imgui.push_style_color(imgui.Col_.button_hovered, RECORD_BUTTON_RED_HOVERED)
        imgui.push_style_color(imgui.Col_.button_active, RECORD_BUTTON_RED_ACTIVE)
    record_clicked = imgui.button(record_button_label(recording), imgui.ImVec2(-1, 0))
    if is_recording:
        imgui.pop_style_color(3)

    imgui.begin_disabled(not is_recording)
    marker_clicked = imgui.button(marker_button_label(next_marker), imgui.ImVec2(-1, 0))
    imgui.end_disabled()
    if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled.value):
        imgui.set_tooltip("Note a marker in the recording (shortcut: M).\nOnly while recording.")

    for line in recording_info(recording, now):
        imgui.text_wrapped(line)
    if recording.error is not None:
        imgui.push_style_color(imgui.Col_.text, RED)
        imgui.text_wrapped(recording.error)
        imgui.pop_style_color()

    info = export_info(export)
    if info is not None:
        text, is_error = info
        imgui.spacing()
        if is_error:
            imgui.push_style_color(imgui.Col_.text, RED)
        imgui.text_wrapped(text)
        if is_error:
            imgui.pop_style_color()

    return PanelActions(toggle_recording=record_clicked, marker=marker_clicked)
