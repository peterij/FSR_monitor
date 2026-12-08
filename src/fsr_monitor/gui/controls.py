"""Left panel: device status and current values (layout of Pressure Monitor).

The Record and Marker buttons and the recording/export status are added in step 6.
"""

import math
from dataclasses import dataclass

from imgui_bundle import imgui

from fsr_monitor.models import DeviceStatus, Sample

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


# --- widget ----------------------------------------------------------------------------


def controls_panel(status: DeviceStatus | None, latest: Sample | None) -> None:
    """Draw the left panel."""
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
