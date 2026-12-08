import math
import pickle
from pathlib import Path

from fsr_monitor.models import (
    AppMessage,
    DeviceStatus,
    FsrReading,
    PlaceMarker,
    RecorderStatus,
    RecordingState,
    Sample,
    StartRecording,
    StatusChanged,
    StopRecording,
    finished_recordings,
    marker_text,
)


def test_messages_survive_pickling() -> None:
    # Everything sent between processes goes through pickle.
    messages: list[object] = [
        FsrReading(adc_counts=512.3, n_raw=50),
        Sample(
            t=1.7e9,
            adc_counts=512.3,
            n_raw=50,
            voltage_v=2.5,
            resistance_ohm=9987.0,
            conductance_us=100.1,
        ),
        StatusChanged(DeviceStatus.RECONNECTING, t=1.7e9, detail="no data"),
        RecordingState(RecorderStatus.RECORDING, sqlite_path="x.sqlite", start_t=1.7e9),
        StartRecording(t=1.7e9),
        StopRecording(t=1.7e9),
        PlaceMarker(t=1.7e9, number=3),
    ]
    for message in messages:
        assert pickle.loads(pickle.dumps(message)) == message


def test_sample_with_unknown_resistance_survives_pickling() -> None:
    sample = Sample(
        t=1.7e9,
        adc_counts=0.0,
        n_raw=50,
        voltage_v=0.0,
        resistance_ohm=math.nan,
        conductance_us=0.0,
    )
    copy = pickle.loads(pickle.dumps(sample))
    assert math.isnan(copy.resistance_ohm)


def test_marker_text() -> None:
    assert marker_text(7) == "marker 7"


def test_finished_recordings() -> None:
    messages: list[AppMessage] = [
        StatusChanged(DeviceStatus.CONNECTED, t=1.0),
        RecordingState(RecorderStatus.RECORDING, sqlite_path="a.sqlite", start_t=1.0),
        RecordingState(RecorderStatus.IDLE, sqlite_path="a.sqlite", start_t=1.0, n_samples=9),
        RecordingState(RecorderStatus.IDLE, error="cannot create file"),  # failed start
        RecordingState(RecorderStatus.IDLE, sqlite_path="b.sqlite", error="disk full"),
    ]
    assert finished_recordings(messages) == [Path("a.sqlite"), Path("b.sqlite")]
    assert finished_recordings([]) == []
