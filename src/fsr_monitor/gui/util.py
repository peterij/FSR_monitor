"""Small helpers shared by the GUI modules."""

from pathlib import Path

import imgui_bundle
import numpy as np
import numpy.typing as npt
from imgui_bundle import (  # hello_imgui is compiled code with a stub only
    hello_imgui,  # pyright: ignore[reportMissingModuleSource]
    imgui,
)

type FloatArray = npt.NDArray[np.float64]

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
"""Images shipped with the package: `letis.ico` (desktop shortcut) and
`app_settings/icon.png`, which hello_imgui uses as the window and taskbar icon."""
IMGUI_BUNDLE_ASSETS_DIR = Path(imgui_bundle.__file__).resolve().parent / "assets"
"""imgui-bundle's own assets: the default fonts (and its own default icon)."""


def use_app_assets() -> None:
    """Tell hello_imgui where the images are; call before `immapp.run`.

    Our folder comes first, so our icon wins over imgui-bundle's default icon.
    imgui-bundle's folder stays as a fallback: without it hello_imgui cannot find
    its default font and falls back to a small monospace font (found in
    pressure_monitor).
    """
    hello_imgui.set_assets_folder(str(ASSETS_DIR))
    hello_imgui.clear_assets_search_paths()
    hello_imgui.add_assets_search_path(str(IMGUI_BUNDLE_ASSETS_DIR))


def em(n: float) -> float:
    """`n` times the font size in pixels. Widths in "em" scale on high-DPI screens."""
    return n * imgui.get_font_size()


def data_range(y: FloatArray) -> tuple[float, float] | None:
    """(min, max) of `y` ignoring NaN (gaps), or None when there is no number."""
    finite = y[np.isfinite(y)]
    return (float(finite.min()), float(finite.max())) if len(finite) else None
