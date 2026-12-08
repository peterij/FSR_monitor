"""The app's assets ship in the package and imgui-bundle's fallback assets exist."""

from fsr_monitor.gui.util import ASSETS_DIR, IMGUI_BUNDLE_ASSETS_DIR


def test_icon_files_present() -> None:
    assert (ASSETS_DIR / "letis.ico").is_file()  # desktop shortcut
    assert (ASSETS_DIR / "app_settings" / "icon.png").is_file()  # window/taskbar


def test_imgui_bundle_default_font_present() -> None:
    # Without this search path hello_imgui falls back to a monospace font.
    assert (IMGUI_BUNDLE_ASSETS_DIR / "fonts" / "DroidSans.ttf").is_file()
