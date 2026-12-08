from fsr_monitor.gui.close_guard import (
    CloseGuard,
    close_question,
    on_answer,
    on_close_request,
)


def test_close_request_is_cancelled_and_asked() -> None:
    guard = CloseGuard()
    assert on_close_request(guard) is True  # cancel: keep the window open
    assert guard.asking


def test_answer_no_keeps_the_window_and_asks_again_next_time() -> None:
    guard = CloseGuard()
    on_close_request(guard)
    on_answer(guard, yes=False)
    assert not guard.asking and not guard.confirmed
    assert on_close_request(guard) is True  # a new click on X asks again
    assert guard.asking


def test_answer_yes_lets_the_window_close() -> None:
    guard = CloseGuard()
    on_close_request(guard)
    on_answer(guard, yes=True)
    assert guard.confirmed and not guard.asking
    assert on_close_request(guard) is False  # the close goes through


def test_repeated_requests_while_asking_stay_cancelled() -> None:
    guard = CloseGuard()
    for _ in range(3):  # e.g. X clicked again while the popup is open
        assert on_close_request(guard) is True
    assert guard.asking and not guard.confirmed


def test_question_text() -> None:
    assert close_question(recording=False) == "Are you sure you want to close the program?"
    text = close_question(recording=True)
    assert text.startswith("A recording is running.")
    assert "stop the recording and save it" in text
    assert text.endswith("Are you sure you want to close the program?")
