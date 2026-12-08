"""A stand-in for AcquisitionProcess as the GUI sees it (gui.app.Control)."""

from fsr_monitor.models import marker_text


class FakeControl:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float]] = []

    def place_marker(self, t: float, number: int) -> None:
        self.calls.append((marker_text(number), t))

    def start_recording(self, t: float) -> None:
        self.calls.append(("start", t))

    def stop_recording(self, t: float) -> None:
        self.calls.append(("stop", t))
