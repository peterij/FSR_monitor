import logging
import sys

import pytest

from fsr_monitor.keep_awake import (
    ES_CONTINUOUS,
    ES_SYSTEM_REQUIRED,
    SleepBlocker,
    set_thread_execution_state,
)


class FakeWindows:
    def __init__(self, result: int = ES_CONTINUOUS) -> None:
        self.result = result
        self.calls: list[int] = []

    def __call__(self, flags: int) -> int:
        self.calls.append(flags)
        return self.result


def test_block_and_unblock() -> None:
    windows = FakeWindows()
    blocker = SleepBlocker(windows)
    assert not blocker.blocked
    blocker.set_blocked(True)
    assert blocker.blocked
    blocker.set_blocked(False)
    assert not blocker.blocked
    assert windows.calls == [ES_CONTINUOUS | ES_SYSTEM_REQUIRED, ES_CONTINUOUS]


def test_windows_is_only_called_when_the_state_changes() -> None:
    windows = FakeWindows()
    blocker = SleepBlocker(windows)
    blocker.set_blocked(False)  # already allowed: nothing to do
    for _ in range(5):
        blocker.set_blocked(True)
    assert windows.calls == [ES_CONTINUOUS | ES_SYSTEM_REQUIRED]


def test_failure_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    windows = FakeWindows(result=0)
    blocker = SleepBlocker(windows)
    with caplog.at_level(logging.WARNING):
        blocker.set_blocked(True)
        blocker.set_blocked(True)  # no retry, so no flood of warnings
    assert len(windows.calls) == 1
    assert len(caplog.records) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows API")
def test_real_windows_call() -> None:
    # Harmless: blocks automatic sleep for this thread and immediately allows it again.
    assert set_thread_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) != 0
    assert set_thread_execution_state(ES_CONTINUOUS) & ES_SYSTEM_REQUIRED
