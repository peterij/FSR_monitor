"""Keep Windows from going to sleep automatically while a recording runs.

While the laptop sleeps no program runs, so a recording would get a gap. Windows lets
a program say "the system is in use, do not sleep when idle" with
`SetThreadExecutionState` (the mechanism video players use). It only prevents
*automatic* sleep: closing the lid, the Start menu "Sleep" button and a low battery
still put the laptop to sleep. The screen may still turn off.

The request belongs to the thread that made it and ends when that thread ends. So
`SleepBlocker` must be used from one long-lived thread: the recorder thread, which
knows when a recording starts and stops.
"""

import ctypes
import logging
import sys
from collections.abc import Callable

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
"""The setting stays in effect until the next call (instead of a one-off nudge)."""
ES_SYSTEM_REQUIRED = 0x00000001
"""The system is in use: do not sleep when idle."""


def set_thread_execution_state(flags: int) -> int:
    """Call the Windows API. Returns the previous state, or 0 on failure.

    On other platforms it does nothing (and reports success).
    """
    if sys.platform != "win32":
        return ES_CONTINUOUS
    function = ctypes.windll.kernel32.SetThreadExecutionState
    function.argtypes = [ctypes.c_uint32]
    function.restype = ctypes.c_uint32
    result: int = function(flags)
    return result


class SleepBlocker:
    """Turns sleep prevention on or off; calls Windows only when that changes."""

    def __init__(self, set_state: Callable[[int], int] = set_thread_execution_state) -> None:
        self._set_state = set_state
        self._blocked = False

    @property
    def blocked(self) -> bool:
        return self._blocked

    def set_blocked(self, blocked: bool) -> None:
        if blocked == self._blocked:
            return
        self._blocked = blocked
        flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED if blocked else ES_CONTINUOUS
        if self._set_state(flags) == 0:
            # Not worth stopping a recording for: the power settings still apply.
            log.warning("Windows refused to change the sleep setting (blocked=%s)", blocked)
        elif blocked:
            log.info("Automatic sleep is prevented while recording")
        else:
            log.info("Automatic sleep is allowed again")
