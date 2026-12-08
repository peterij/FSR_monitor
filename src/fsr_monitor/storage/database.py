"""SQLite storage for recordings: schema, writing and reading back.

Plain functions around a `sqlite3.Connection`. A connection may only be used by the
thread that opened it, so the recorder thread owns it from open to close.

WAL mode ("write-ahead log") makes writes fast and keeps the file readable after a
crash: committed data is in the `-wal` file next to the database until a checkpoint
copies it into the main file (done on close).
"""

import math
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    t_unix         REAL NOT NULL,     -- wall-clock time, seconds since 1970 (UTC)
    t_elapsed      REAL NOT NULL,     -- seconds since the start of the recording
    adc_counts     REAL NOT NULL,     -- mean of the raw ADC readings (0 ... 1023)
    n_raw          INTEGER NOT NULL,  -- number of raw readings averaged
    voltage_v      REAL,              -- voltage at A0
    resistance_ohm REAL,              -- FSR resistance; NULL when not pressed
    conductance_us REAL               -- 1 / resistance in microsiemens; 0 when not pressed
);
CREATE TABLE IF NOT EXISTS metadata (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    t_unix  REAL NOT NULL,
    message TEXT NOT NULL
);
"""

SampleRow = tuple[float, float, float, int, float, float, float]
"""(t_unix, t_elapsed, adc_counts, n_raw, voltage_v, resistance_ohm, conductance_us).
An unknown converted value is NaN here and NULL in the file."""

COLUMNS = (
    "t_unix",
    "t_elapsed",
    "adc_counts",
    "n_raw",
    "voltage_v",
    "resistance_ohm",
    "conductance_us",
)


def open_database(path: Path) -> sqlite3.Connection:
    """Create (or open) a recording database in WAL mode with the schema."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def journal_mode(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA journal_mode").fetchone()
    return str(row[0])


def write_metadata(conn: sqlite3.Connection, items: Mapping[str, str]) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)", list(items.items())
    )


def _nan_to_null(value: float) -> float | None:
    return None if math.isnan(value) else value


def _null_to_nan(value: float | None) -> float:
    return math.nan if value is None else float(value)


def insert_samples(conn: sqlite3.Connection, rows: Iterable[SampleRow]) -> None:
    # An unknown converted value (NaN) is stored as NULL, explicitly.
    conn.executemany(
        "INSERT INTO samples VALUES (?, ?, ?, ?, ?, ?, ?)",
        ((*r[:4], *(_nan_to_null(v) for v in r[4:])) for r in rows),
    )


def delete_samples_from(conn: sqlite3.Connection, t_unix: float) -> int:
    """Delete samples taken at or after `t_unix`; returns how many were deleted."""
    return conn.execute("DELETE FROM samples WHERE t_unix >= ?", (t_unix,)).rowcount


def insert_event(conn: sqlite3.Connection, t_unix: float, message: str) -> None:
    conn.execute("INSERT INTO events (t_unix, message) VALUES (?, ?)", (t_unix, message))


def close_database(conn: sqlite3.Connection) -> None:
    """Commit, copy the WAL into the main file (so it is self-contained), close."""
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()


# --- reading back (tests, export) ----------------------------------------------------


REQUIRED_TABLES = ("samples", "metadata", "events")


def check_is_recording(path: Path) -> None:
    """Raise ValueError if `path` is not a recording made by this app."""
    with _open_existing(path) as conn:
        try:
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        except sqlite3.DatabaseError as e:  # e.g. "file is not a database"
            raise ValueError(f"not a recording: {e}") from e
    tables = {str(r[0]) for r in rows}
    missing = [t for t in REQUIRED_TABLES if t not in tables]
    if missing:
        raise ValueError(f"not a recording: missing table(s) {', '.join(missing)}")


def count_samples(path: Path) -> int:
    with _open_existing(path) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM samples").fetchone()[0])


def iter_samples(path: Path) -> Iterator[SampleRow]:
    """Yield samples one by one, without loading the whole recording into memory.

    Committed data that is still only in the `-wal` file (e.g. after a crash) is
    included: SQLite reads it automatically. A NULL value is returned as NaN.
    """
    with _open_existing(path) as conn:
        cursor = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM samples ORDER BY rowid")
        for r in cursor:
            yield (
                float(r[0]),
                float(r[1]),
                float(r[2]),
                int(r[3]),
                _null_to_nan(r[4]),
                _null_to_nan(r[5]),
                _null_to_nan(r[6]),
            )


def read_samples(path: Path) -> list[SampleRow]:
    return list(iter_samples(path))


def read_metadata(path: Path) -> dict[str, str]:
    with _open_existing(path) as conn:
        rows = conn.execute("SELECT key, value FROM metadata").fetchall()
    return {str(k): str(v) for k, v in rows}


def read_events(path: Path) -> list[tuple[float, str]]:
    with _open_existing(path) as conn:
        rows = conn.execute("SELECT t_unix, message FROM events ORDER BY rowid").fetchall()
    return [(float(t), str(m)) for t, m in rows]


def recording_duration_s(path: Path) -> float:
    """Elapsed time of the last sample (0 for an empty recording)."""
    with _open_existing(path) as conn:
        return float(conn.execute("SELECT COALESCE(MAX(t_elapsed), 0) FROM samples").fetchone()[0])


IntervalRow = tuple[
    int, float | None, float | None, float | None, float | None, float | None, float | None,
    float, int,
]  # fmt: skip
"""(interval index k, voltage mean, voltage min, voltage max, conductance mean,
conductance min, conductance max, ADC count mean, number of samples). Interval k
covers elapsed time [k * interval_s, (k + 1) * interval_s). A value is None if it is
unknown in the whole interval (NULL values are ignored by AVG/MIN/MAX)."""

_INTERVAL_KEY = "CAST(t_elapsed / ? AS INTEGER)"  # t_elapsed >= 0, so this is floor()


def count_intervals(path: Path, interval_s: float) -> int:
    """Number of intervals that contain at least one sample."""
    with _open_existing(path) as conn:
        row = conn.execute(
            f"SELECT COUNT(DISTINCT {_INTERVAL_KEY}) FROM samples", (interval_s,)
        ).fetchone()
    return int(row[0])


def iter_interval_stats(path: Path, interval_s: float) -> Iterator[IntervalRow]:
    """Mean / min / max per interval, computed by SQLite (the samples are untouched).

    Intervals without any sample (e.g. while the device was disconnected) are absent.
    """
    query = (
        f"SELECT {_INTERVAL_KEY} AS k, AVG(voltage_v), MIN(voltage_v), MAX(voltage_v), "
        "AVG(conductance_us), MIN(conductance_us), MAX(conductance_us), AVG(adc_counts), "
        "COUNT(*) FROM samples GROUP BY k ORDER BY k"
    )
    with _open_existing(path) as conn:
        for r in conn.execute(query, (interval_s,)):
            yield (
                int(r[0]),
                _float_or_none(r[1]),
                _float_or_none(r[2]),
                _float_or_none(r[3]),
                _float_or_none(r[4]),
                _float_or_none(r[5]),
                _float_or_none(r[6]),
                float(r[7]),
                int(r[8]),
            )


def _float_or_none(value: float | None) -> float | None:
    return None if value is None else float(value)


def _open_existing(path: Path) -> "closing[sqlite3.Connection]":
    """`with _open_existing(path) as conn`: the connection is always closed again.

    (A `sqlite3.Connection` used as a context manager only commits; it does not close.)
    Checks that the file exists, because `sqlite3.connect` would silently create an
    empty database.
    """
    if not path.is_file():
        raise FileNotFoundError(path)
    return closing(sqlite3.connect(path))
