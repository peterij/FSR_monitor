"""Data shared between the parts of the app: readings, samples, statuses, commands.

All classes are frozen dataclasses: immutable and picklable, so they can travel
safely through (multiprocessing) queues between processes and threads.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path


@dataclass(frozen=True)
class FsrReading:
    """What a device returns: the mean of all raw ADC readings in one period."""

    adc_counts: float  # mean ADC count, 0 ... 1023 (a float: it is a mean)
    n_raw: int  # how many raw readings were averaged


@dataclass(frozen=True)
class Sample:
    """One 20 Hz measurement, as plotted and recorded."""

    t: float  # Unix time (s)
    adc_counts: float  # stored always: everything else can be recomputed from it
    n_raw: int
    voltage_v: float  # voltage at A0
    resistance_ohm: float  # FSR resistance; NaN when unknown (no touch: count 0)
    conductance_us: float  # 1 / resistance in microsiemens; 0 when not touched


class DeviceStatus(Enum):
    CONNECTING = "connecting"  # first attempt after start
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"  # device gone; retrying every few seconds
    STOPPED = "stopped"


# Messages from the acquisition worker (to GUI and recorder)


@dataclass(frozen=True)
class StatusChanged:
    status: DeviceStatus
    t: float
    detail: str = ""


# Everything the acquisition worker publishes.
type WorkerMessage = Sample | StatusChanged


# Recording: commands from the GUI to the recorder, and the recorder's state


class RecorderStatus(Enum):
    IDLE = "idle"
    RECORDING = "recording"


@dataclass(frozen=True)
class RecordingState:
    """Sent by the recorder when a recording starts or stops, after each write to disk
    (about once per second), and on errors."""

    status: RecorderStatus
    sqlite_path: str | None = None  # absolute path of the current (or last) recording
    start_t: float | None = None  # Unix time of the Start click
    n_samples: int = 0  # samples written to the file so far
    error: str | None = None  # set when recording failed (e.g. disk full); then stopped


@dataclass(frozen=True)
class StartRecording:
    """Record the samples taken from `t` (the moment of the click) on."""

    t: float


@dataclass(frozen=True)
class StopRecording:
    """Record the samples taken before `t` (the moment of the click), then close."""

    t: float


@dataclass(frozen=True)
class PlaceMarker:
    """Note "marker <number>" at `t` (the click) in the events of the current recording."""

    t: float
    number: int


def marker_text(number: int) -> str:
    """The text of a marker, in the events table / Excel and next to the plot line."""
    return f"marker {number}"


type RecordingCommand = StartRecording | StopRecording | PlaceMarker

# Everything the acquisition process sends to the GUI: the worker's messages and the
# recorder's state.
type AppMessage = WorkerMessage | RecordingState


def finished_recordings(messages: Iterable[AppMessage]) -> list[Path]:
    """Recordings that ended in `messages` (these must be exported to Excel).

    The recorder publishes an IDLE state *with* a file path exactly once per
    recording: when it stops (normally, on app exit, or after a write error). A
    failed start has no path.
    """
    return [
        Path(m.sqlite_path)
        for m in messages
        if isinstance(m, RecordingState)
        and m.status == RecorderStatus.IDLE
        and m.sqlite_path is not None
    ]


# Excel export status (inside the GUI process only; not sent between processes)


class ExportState(Enum):
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True)
class ExportStatus:
    state: ExportState
    sqlite_path: Path
    xlsx_path: Path
    error: str | None = None
    averaged: bool = False  # the Excel file has one row per second (longer than one day)
