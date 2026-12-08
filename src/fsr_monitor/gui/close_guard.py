"""Ask for confirmation before the window closes (X button, Alt+F4).

How closing works: when the user clicks X, GLFW (the library that manages the window)
sets its "should close" flag, and imgui-bundle sets `app_shall_exit` and stops after
the current frame. To cancel, both flags must be reset during that frame; otherwise
GLFW reports the close again in every following frame.

- `CloseGuard` + `on_close_request` / `on_answer`: the decision logic, pure and
  tested.
- `cancel_window_close()`: resets both flags. The only code that talks to GLFW
  (through `ctypes` and the `glfw3.dll` that imgui-bundle ships).
- `close_confirmation_popup()`: the modal Yes / No dialog.
"""

import ctypes
import logging
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import imgui_bundle

# hello_imgui is compiled code with a type stub only (no .py source), hence the ignore.
from imgui_bundle import hello_imgui, imgui  # pyright: ignore[reportMissingModuleSource]

from fsr_monitor.config import APP_NAME

log = logging.getLogger(__name__)

POPUP_TITLE = f"Close {APP_NAME}?"


@dataclass
class CloseGuard:
    asking: bool = False
    """The confirmation popup is (or must be) shown."""
    confirmed: bool = False
    """The user answered Yes: let the window close."""


# --- pure logic -----------------------------------------------------------------------


def on_close_request(guard: CloseGuard) -> bool:
    """The window is about to close. Returns True if the close must be cancelled."""
    if guard.confirmed:
        return False
    guard.asking = True
    return True


def on_answer(guard: CloseGuard, yes: bool) -> None:
    guard.asking = False
    guard.confirmed = yes


def close_question(recording: bool) -> str:
    question = "Are you sure you want to close the program?"
    if recording:
        return (
            "A recording is running.\nClosing will stop the recording and save it.\n\n" + question
        )
    return question


# --- talking to GLFW / imgui-bundle -------------------------------------------------------


@cache
def _glfw() -> ctypes.CDLL | None:
    """The glfw3.dll that imgui-bundle uses, or None if it cannot be loaded."""
    try:
        dll = ctypes.CDLL(str(Path(imgui_bundle.__file__).parent / "glfw3.dll"))
    except OSError:
        log.warning("glfw3.dll not found: a cancelled close may be asked again")
        return None
    dll.glfwSetWindowShouldClose.argtypes = [ctypes.c_void_p, ctypes.c_int]
    dll.glfwSetWindowShouldClose.restype = None
    return dll


def cancel_window_close() -> None:
    """Keep the window open after the user asked to close it."""
    hello_imgui.get_runner_params().app_shall_exit = False
    glfw = _glfw()
    # Not in imgui-bundle's type stubs, hence getattr; returns the GLFWwindow* as int.
    address = getattr(hello_imgui, "get_glfw_window_address", lambda: 0)()
    if glfw is not None and isinstance(address, int) and address != 0:
        glfw.glfwSetWindowShouldClose(address, 0)


def close_window() -> None:
    hello_imgui.get_runner_params().app_shall_exit = True


def close_requested() -> bool:
    return hello_imgui.get_runner_params().app_shall_exit


# --- the popup ---------------------------------------------------------------------------


def close_confirmation_popup(guard: CloseGuard, recording: bool) -> None:
    """Show the modal Yes / No popup while `guard.asking`. Call once per frame, at the
    top level of the frame (not inside a child window).

    Escape counts as No.
    """
    if guard.asking and not imgui.is_popup_open(POPUP_TITLE):
        imgui.open_popup(POPUP_TITLE)
    center = imgui.get_main_viewport().get_center()
    imgui.set_next_window_pos(center, imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5))
    opened, _ = imgui.begin_popup_modal(POPUP_TITLE, None, imgui.WindowFlags_.always_auto_resize)
    if not opened:
        return
    imgui.text(close_question(recording))
    imgui.spacing()
    button = imgui.ImVec2(imgui.get_font_size() * 6, 0)
    yes = imgui.button("Yes", button)
    imgui.same_line()
    no = imgui.button("No", button)
    imgui.set_item_default_focus()
    if imgui.is_key_pressed(imgui.Key.escape):
        no = True
    if yes or no:
        on_answer(guard, yes)
        imgui.close_current_popup()
        if yes:
            close_window()
    imgui.end_popup()
