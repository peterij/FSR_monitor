# FSR Monitor

Reference projects (read-only: copy code from them, never change them):
`../Pressure_monitor` (LabJack U6, polled, calibration from constants, splash) and
`../baro_pressure` (Arduino Uno over USB serial, streaming, own firmware, calibration
with known masses). This app is closest to Baro Pressure.

Desktop GUI for the lab. Reads **a force-sensitive resistor (FSR) with an Arduino Uno**
(USB serial),
shows the data as live scrolling plots, and can **record** the measurements safely to
SQLite and export them to Excel.

The FSR sits between 5 V and A0, with a fixed resistor R_fix = 10 kΩ from A0 to GND
(voltage divider). The Uno's 10-bit ADC uses 5 V as reference, so the reading is
ratiometric (supply variations cancel): `V = raw / 1024 * 5 V` and
`R_fsr = R_fix * (1024 / raw - 1)`. raw = 0 (no touch, R_fsr very large) gives an
unknown resistance (NaN, empty cell), not infinity. The app shows the A0 voltage and
the FSR resistance; force (N) comes later from a calibration with known weights, with
a **non-linear** fit (an FSR's conductance 1/R is only roughly proportional to force;
user's decision: voltage + resistance first, force later). The mean raw ADC count per
sample and the number of readings averaged are always stored, so every converted value
can be recomputed later.

## Language and communication

- **Everything in the repository is English**: code, identifiers, comments, docstrings,
  UI text, commit messages, README.
- The user may write in Dutch; reply in the user's language.
- The user has a scientific-Python background, not web/app development. Prefer simple,
  explicit code over clever abstractions, and explain design choices briefly.

## Workflow (how we work)

- Work in numbered steps (see Implementation order). Each step: code + tests + green
  checks; then the user tries it. **Commit and push only when the user asks.**
- Ask the user when a decision is theirs (layout, wording, trade-offs): offer 2–4
  concrete options with a recommendation, using mock-ups where it helps.
- **Measure, don't assume.** Timing, frame rates, CPU use, file sizes and export times
  are measured and the numbers are written into this file with the decision they led
  to ("Measured: ..."). Same for surprises found while debugging ("Found: ...").
- **Hardware is checked by the user**, never by Claude: Claude writes
  `scripts/check_arduino.py`, the user runs it and pastes the output; Claude
  interprets it. Read the log file (`recordings/fsr-monitor.log`) and the recordings
  (`.sqlite`, with numbers: rates, gaps, outliers, drift) to diagnose lab issues.
- **After a code change the user must restart the app** before judging a lab result.
  Found (Baro Pressure): a "new" bug in a recording came from an app started before
  the fix.
- When a device library's behaviour matters (defaults, units, what resets what),
  **read the library source** and the datasheet, and write the findings here.
- Check GUI changes visually: run the app with the fake device and look at a
  screenshot. If the screen is locked (screen captures show only the wallpaper),
  render instead: run the window briefly (hidden `--exit-after SECONDS` option), then
  `hello_imgui.final_app_window_screenshot()` returns the last frame (numpy array).
- Only change files inside this project folder.
- Keep this file up to date as decisions are made; it is the project's memory.

## Background: why this design

- An earlier PyQt app in the lab became unstable over time, especially after
  screensaver, sleep, or closing/opening the laptop lid. Causes: USB devices disappear
  or get a new handle after suspend, I/O ran on the GUI thread, and there was no
  reconnect logic. The fix is architecture, not language.
- We use **imgui-bundle** (immediate mode): the GUI is one function that runs every
  frame, top to bottom, with no callbacks or signals/slots.

## Tooling

- Project manager: **uv** (`uv add`, `uv sync`, `uv run`). Do not use conda/pip directly.
- Python: **uv-managed** CPython 3.12 (`.python-version`; `[tool.uv]
  python-preference = "only-managed"`), so the venv does not depend on another
  installation such as Miniconda. New machine: `uv python install 3.12`, then
  `uv sync`. Rebuild the venv only while the app is closed
  (`uv venv --clear --managed-python`, then `uv sync --locked`).
- Package layout: `src/fsr_monitor/`. Entry points:
  - `[project.scripts]` `fsr-monitor = "fsr_monitor.main:main"`: the app from a terminal
    (`uv run fsr-monitor`), logs also shown there (development).
  - `[project.gui-scripts]` `fsr-monitor-gui = "fsr_monitor.main:main"`: the same app **without
    a terminal window** (`.venv\Scripts\fsr-monitor-gui.exe`, runs `pythonw`), for a desktop
    shortcut in the lab. Closing a terminal window kills the app without asking.
  - `[project.scripts]` `fsr-monitor-export = "fsr_monitor.export_cli:main"`.
  - `main()` accepts `--fake`: run with the simulated device (development, no
    hardware); without it the real device is used. Hidden `--exit-after SECONDS`
    (`argparse.SUPPRESS`) for screenshots and measurements.
- Dependencies: `imgui-bundle` (imgui + implot), `numpy`, `openpyxl` (Excel export),
  `pyserial` (+ dev `types-pyserial`).
- Dev: `pyright` (**strict**, `[tool.pyright]` with `venvPath = "."`, `venv = ".venv"`),
  `ruff`, `pytest`, `types-openpyxl`, type stubs for the device library if they exist
  (e.g. `types-pyserial`: then no `ignore` comments are needed), `pre-commit` (local
  hooks with `language: system` via `uv run`, so they use the project venv:
  `ruff check --fix`, `ruff format`, `pyright`).
- Author in `pyproject.toml`: name only (no email).
- Platform: Windows laptop. Install the Arduino IDE first (brings the
  Arduino USB driver; also needed to upload the firmware).
- An untyped device library: confine all its usage to `devices/arduino.py`, wrap it
  behind a small typed Protocol there, convert results to plain `float`, and use
  narrowly targeted `# pyright: ignore[...]` comments in that file only (check which
  ones are really needed by removing them and running pyright). Never relax strict
  mode project-wide.
- `gh` (GitHub CLI) is not installed on the development machine: tags are pushed with
  git, the GitHub release page is made by the user in the browser.
- Found: the user's shell may have `VIRTUAL_ENV` pointing at Miniconda; uv prints a
  warning and correctly ignores it (uses `.venv`). Harmless.

## Architecture

Strict separation between **devices**, **storage**, **workers**, **gui** and **tests**.
Dependencies point one way only (no cycles):

```
config, models, devices, storage     ← depend on nothing else in the project
        ▲
workers                              ← devices, storage, config, models
        ▲
gui                                  ← only config and models (never workers)
        ▲
main.py, export_cli.py               ← wire everything together
```

```
src/fsr_monitor/
  __init__.py            # empty
  main.py                # wires config, devices, workers and GUI; entry point main()
  app_logging.py         # setup_logging(): terminal (if any) + log file, every process
  keep_awake.py          # SleepBlocker: no automatic Windows sleep while recording
  export_cli.py          # fsr-monitor-export command (uses storage/excel.py)
  config.py              # APP_NAME/APP_ID/AUTHOR/...; frozen dataclasses: device
                         # settings, sample rate, plot windows + y-axes, history,
                         # recording settings, data folder
  calibration.py         # pure math: converted value from raw, zero, calibration fit
  assets/                # app_settings/icon.png (window icon), letis.ico (shortcut);
                         # (optional) logo source + splash logo
  models.py              # everything shared between the parts: Sample, statuses,
                         # messages/commands, RecordingState, ExportStatus, and small
                         # pure helpers (finished_recordings, marker_text)
  devices/
    base.py              # Protocol FsrDevice: open() / read() / close()
    arduino.py          # real implementation (only file that imports the library)
    fake.py              # FakeFsrDevice for development and tests
  storage/               # files on disk; pure functions, no threads
    database.py          # SQLite: schema, open with WAL, insert batch, read back
    naming.py            # file names from recording start time
    excel.py             # export_to_excel(): SQLite → .xlsx (the only Excel writer)
    calibration_file.py  # (optional) calibration.json: atomic write, load at start
  workers/               # things that run in the background
    acquisition.py       # AcquisitionWorker: reads device at fixed rate, reconnects,
                         # zeroes, publishes Samples (step()/run(), no thread code)
    acquisition_process.py # runs AcquisitionWorker + recorder thread in a child process
    recorder.py          # Recorder + run_recorder(): thread in the acquisition process;
                         # owns the SQLite connection, writes Samples while recording
    exporter.py          # BackgroundExporter: runs export_to_excel in its own process
  gui/
    app.py               # GuiState, message handling, markers, frame, run_gui()
    controls.py          # left panel (status, values, buttons, recording/export status)
    plots.py             # time slider, window selector, markers, time_plot(),
                         # min_max_decimate (pure math + thin widgets)
    y_axis.py            # per-plot y-axis column: Auto + two-handle range slider
    history.py           # SampleHistory: plot data in numpy arrays
    close_guard.py       # "Are you sure?" popup on X / Alt+F4 (only GLFW/ctypes code)
    calibration_dialog.py # (optional) floating calibration window
    splash.py            # (optional) start-up splash screen
    util.py              # FloatArray, em() (font-relative sizes), data_range(),
                         # ASSETS_DIR, use_app_assets()
tests/                   # one test_<module>.py per module, plus helpers:
  fake_clock.py          # FakeClock: time that tests advance by hand
  make_recording.py      # real recording files made with the real Recorder
scripts/
  check_arduino.py      # manual hardware smoke test, run by the user only
  create_shortcut.ps1    # desktop shortcut to fsr-monitor-gui.exe (once per laptop)
firmware/                # (optional) microcontroller sketch, uploaded by the user
README.md                # user + maintainer documentation (written in the last step)
CHANGELOG.md             # release notes, newest first
```

Protocols (small interfaces, mostly for queues) have one meaning per name, e.g.
`MessageSink` (worker output), `CommandSource`, `RecorderInbox`,
`RecordingCommandSource`, `MessageSource`, `Control`, `Exporter`. Code depends on
these, so tests can pass a `queue.Queue` or a fake.

### Devices

- Device protocol: `open() -> bool`, `read() -> FsrReading | None` (a small frozen
  dataclass of plain floats, e.g. the mean values plus the number of raw readings
  averaged), `close() -> None`. **Return `None`/`False` on failure instead of
  raising**, so Pyright forces every caller to handle a missing device.
- Real device class:
  - The constructor never touches hardware; `open()` connects. So it can be created
    cheaply and its factory can be sent to another process.
  - All untyped library calls sit in one small wrapper class behind a typed
    `FsrDeviceConnection` Protocol; the device takes `connect: Callable[[], Connection]`,
    so tests pass a fake connection and test averaging, errors and reconnects
    without hardware.
  - Catch the library's own exceptions and `OSError` (`DEVICE_ERRORS`; never a bare
    `except:`) and return `None`/`False`. Other exceptions are bugs and stay visible.
  - Log only the first failed `open()` of an outage as a warning (the worker retries
    every few seconds; a long outage must not flood the log).
  - `close()` must leave the driver in a state where the next `open()` finds the
    device from scratch after an unplug/sleep (driver-specific; e.g. LabJack:
    `LabJackPython.Close()` resets the UD driver, `u6.U6.close()` alone does not).
  - A picklable factory in `main.py` (`functools.partial(DeviceClass, settings...)`)
    creates the device inside the acquisition process.
  - Measure short durations with `time.perf_counter`, **not** `time.monotonic` (see
    Windows pitfalls).
- **Averaging** (both apps store the mean of all raw readings per sample period). Two
  kinds of device:
  - **Polled** (the PC asks for each reading, e.g. LabJack `getAIN`): `read()` reads
    repeatedly for a fraction of the sample period (config, 0.7 = 35 ms at 20 Hz, at
    least once) and returns the mean; the rest of the period is slack for pacing.
    Measured (U6): ~4.4 ms per round of two channels, 7–10 readings per sample.
  - **Streaming** (the device sends continuously, e.g. a microcontroller over serial):
    `read()` takes every complete line received since the previous `read()` and
    returns their mean, so the averaging window is exactly the sample period. No line
    within a short timeout (e.g. 0.5 s) = device gone (`None`).
- **Serial / microcontroller devices** (found in Baro Pressure; reuse its
  `devices/arduino.py`):
  - **Never change port settings on an open port.** Found: setting
    `serial.timeout` on every read made pyserial reconfigure the port; the Uno's USB
    chip then reset its serial line and **25 % of the lines were damaged**. Open once
    with a fixed timeout (`serial.Serial(port, baud, timeout=0.02)`); regression test
    with a fake `serial.Serial`.
  - Opening the port **restarts an Arduino Uno** (~0.6 s until the sketch runs).
    Readings sent before the restart can still be waiting in the buffer: accept
    readings only after the firmware's start-up line (or after a grace period if the
    board does not restart). Allow a few seconds for the first reading.
  - Safety net in the parser: reject only values the **sensor's registers cannot
    hold** (damaged lines), never values outside the *specified* range. Found: a cap
    at the specified maximum turned a large load into "no data" and an endless
    reconnect loop. Above the specified range: accept, and log one warning per
    connection.
  - Find the port by USB vendor id (Arduino 0x2341/0x2A03, CH340 0x1A86, FTDI 0x0403)
    unless a port is set in config.
  - Baud rate exact for the board's clock (Uno 16 MHz: 500000 is exact, 115200 is
    2–3.5 % off).
- **Firmware** (optional; user's decision in Baro Pressure): minimal. Read the sensor
  as fast as it can and send every raw reading as one text line (`<v1>,<v2>` + CR LF);
  lines starting with `#` are messages (start-up line with firmware version and
  settings, errors). All averaging and logic in tested Python, so changes need no
  reflash. Built and uploaded by the user with the Arduino IDE; library defaults
  checked in the library source (e.g. default I2C address, units, which setting
  resets the power mode, whether the data-ready flag needs the interrupt source
  enabled).
- Fake device: same interface; smooth synthetic signals (sine + noise, seeded), with a
  known true calibration so calibration tests can check the fit; can be told to fail
  after N reads or for a period (unplug/sleep simulation), with an injected clock.

### Workers and data flow

```
acquisition process (child; own GIL)                              GUI process
┌──────────────────────────────────────────────────────────┐
│ AcquisitionWorker ──every message──► Tee ──► messages (mp.Queue) ──► GUI
│   (main thread)                       └───► inbox (queue.Queue)       │
│                                                  ▼                    │
│                     Recorder thread (run_recorder) ──► SQLite (WAL)    │
│                       └── RecordingState ──► messages ──► GUI          │
└──────────────────────────────────────────────────────────┘          │
  commands (mp.Queue): device commands (e.g. Zero) ──► AcquisitionWorker ◄───┤
  recording_commands (mp.Queue): Start/StopRecording(t), PlaceMarker(t, n) ──► Recorder ◄─┘
  GUI process: recording ended ──► BackgroundExporter (export process) ──► Excel (.xlsx)
```

- **No I/O on the GUI thread.** No device access, no SQLite, no Excel writing in the GUI.
- **Acquisition runs in a separate process, not a thread** (`multiprocessing`, "spawn").
  Measured: while the user drags or resizes the window, Windows runs a modal loop
  inside the GUI thread and imgui-bundle **holds the GIL**, so every other thread in
  the GUI process freezes (a 3 s drag gave a 3 s gap in the data). A process has its
  own GIL; messages wait in a `multiprocessing.Queue` until the GUI drains them.
  - The device is created *inside* the child via a picklable factory.
  - The child stops when its stop event is set **or the parent process died**
    (`StopOrOrphaned`; noticed within ~0.5 s), so it never keeps the device open
    alone, and closes an active recording cleanly (no Excel is written then).
  - `stop()` drains the queue while joining (a child does not exit until its queued
    data has been read) and terminates as a last resort.
  - Anything that must not lose data while the GUI is blocked (recording!) must not
    depend on a thread in the GUI process.
  - Measured: no samples lost while the GUI did not read the queue for 3 s.
- Communication only via queues and immutable, picklable `@dataclass(frozen=True)`
  objects. Never share lists/dicts between threads. Messages to the GUI:
  `AppMessage = WorkerMessage | RecordingState`.
- AcquisitionWorker:
  - The loop body is `step()`, which returns how long to wait; `run()` repeats
    `step()` + wait. Tests call `step()` directly with a fake clock (no threads).
  - Fixed rate: pace with **`time.perf_counter`** and a deadline that advances by one
    period per step (no drift). Measured: with `time.monotonic` the gaps between
    samples were 0–98 ms (its 15.6 ms ticks), with `perf_counter` 41–64 ms.
  - Timestamp: `time.time()` of the *deadline*, taken together with the pacing clock
    **before** `read()` (`t = wall - (now - deadline)`), so caught-up samples stay
    evenly spaced and the duration of `read()` (2–34 ms on real hardware) does not
    put samples out of order.
  - Up to 1 s behind: catch up (no samples lost). More (laptop sleep): skip the
    missed samples (`MAX_CATCH_UP_S`).
  - Waits ≤ 0.1 s use `time.sleep` (precise); longer waits use `stop.wait`.
  - "Device gone" is a normal state: status `RECONNECTING`, close, wait ~2 s, try
    `open()` again, forever. Never crash the loop. Publish status changes to the GUI.
  - Runtime state that changes measurements (zero offsets, calibration) is owned by
    the worker, changed via commands, and published as messages (also once at start,
    so the recorder knows the current values). Zero = mean of the next N samples (N
    from a duration, e.g. 1 s), so a Zero during an outage finishes after reconnecting.
  - Measured: 20.00 samples/s at 0.5–1.4 % of one CPU core.
- Graceful shutdown: workers stop via an event; on app exit an active recording is
  stopped cleanly. Order inside the child: acquisition loop ends, then the recorder
  handles its remaining inbox and closes the recording, then the process exits.

### Recording (SQLite with WAL) and export

- **The recorder is a thread inside the acquisition process** (`Recorder` = logic
  without threads, tested with fake clocks; `run_recorder()` = the thread loop). So
  recording continues while the GUI is blocked, and a slow disk never delays a
  measurement. It receives *every* worker message (via `Tee`).
- **Exact start/stop**: commands and samples come through different queues, so their
  order is unknown. Start/Stop commands carry the click time; a recording contains
  exactly the samples with `start ≤ t < stop`. While idle the recorder keeps the last
  5 s of samples; on stop it handles the inbox first and removes buffered *and
  already committed* rows with `t ≥ stop`.
- File names from the start time without colons (Windows):
  `recordings/recording_YYYY-MM-DD_HH-MM-SS.sqlite` (+ `.xlsx`), `_2`, `_3`… if taken.
- SQLite: `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`. The recorder thread
  **owns** the connection. Insert in batches (`executemany`), commit every ~1 s
  (`RecordingSettings`).
- Schema: `samples` (`t_unix`, `t_elapsed`, raw values **and** converted values, number
  of raw readings averaged; a converted value that is unknown, e.g. not calibrated or
  not zeroed, is NULL), `metadata` (key/value: start time, rate, app version, channels,
  the conversion formula as text, zero and calibration at start), `events` (start/stop,
  device status changes, zero and calibration changes, markers). The recorder tracks
  zero and calibration while idle; only *changes* during a recording become events.
- Errors (cannot create the file, disk full) never crash the thread: the recording
  stops, committed data is kept, and the error is shown in the GUI.
- A disconnect does **not** stop a recording: it leaves a gap and logs an event.
- On stop: flush, `PRAGMA wal_checkpoint(TRUNCATE)`, close; then export to Excel
  **in the background** (a separate process, `ProcessPoolExecutor`, spawn: exporting
  costs seconds of CPU, which in a thread would compete with the GUI for the GIL).
  - Trigger: `models.finished_recordings(messages)` = `RecordingState` IDLE *with* a
    path (published exactly once per finished recording, also after a write error).
    The GUI queues them in `GuiState.pending_exports`; on app exit `main()` exports
    recordings reported in the leftover messages and waits for the exporter (logged).
  - `storage/excel.py::export_to_excel()` is the **single** Excel writer (app and
    command): openpyxl write-only mode, rows streamed, written to
    `<stem>.partial.xlsx` then renamed (never a half-written file), no overwrite
    unless asked, `ValueError` if the file is not a recording. openpyxl's stubs do not
    know the write-only sheet methods: only a small `_Sheet` wrapper touches them, via
    an explicitly `Any`-typed attribute.
  - Sheets: "Data" (Date-time (local), Elapsed (s), converted values, raw values, raw
    readings), "Metadata" (key/value; first row `excel_data` says full or averaged),
    "Events" (date-time, elapsed, message). An unknown value is an **empty cell**,
    never 0 or NaN.
  - Excel limit 1,048,576 rows per sheet: continue on "Data 2", "Data 3", ...
  - Long recordings: longer than **one day** (both apps' choice) get one row per
    second in Excel (mean/min/max of the main values, so spikes stay visible, plus the
    number of samples; computed by SQLite `GROUP BY CAST(t_elapsed / 1 AS INTEGER)`);
    `--full` forces every sample. **The .sqlite always keeps every sample** and is the
    source of truth.
  - Measured (20 Hz): 3 h = 216,000 samples → export 35 s, `.sqlite` 11.7 MB, `.xlsx`
    12.7 MB, one sheet. 3 days averaged per second → 259,200 rows, ~3 min, 10.6 MB
    (every sample would be ~22 min, 5 sheets, ~170 MB).
- `fsr-monitor-export` command exports existing recordings (after a crash; committed data
  in the `-wal` file is read automatically). Files and folders (PowerShell does not
  expand `*`), skip existing `.xlsx` unless `--overwrite`, `--full`, errors per file,
  exit code 1 if anything failed. Which files to do is a pure function (`plan_jobs()`).
- **No automatic sleep while recording** (`keep_awake.py`): nothing can be measured
  while the laptop sleeps (all processes are frozen). `SetThreadExecutionState
  (ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` from the recorder thread (Windows ties it to
  the calling thread), only when the state changes, released on exit; a refused call
  is logged, not raised. It only prevents *idle* sleep; lid close still sleeps, hence
  the lab laptop settings.

### GUI layout (standard for lab apps; user's decision in both projects)

Use this layout, widgets and rules (code in `../Pressure_monitor` and
`../baro_pressure`); only the number of plots and the values in the left panel differ
per app.

Started with:
`immapp.run(frame, window_title=APP_NAME, window_size=(1200, 700), fps_idle=30, with_implot=True)`.
`fps_idle` is the redraw rate when idling: 3 s after the last mouse/keyboard input
imgui-bundle lowers the frame rate to save CPU. Measured: `fps_idle=10` gave 9–15
uneven frames/s and the 20 Hz plot visibly stuttered; `30` gives ~21.5 even frames/s
(Windows timer steps of ~15.6 ms) at 7–9 % of one CPU core, about one new sample per
frame; `60` gave ~34 frames/s at twice the CPU. Only drawing is affected. Raise it if
the sample rate is raised a lot.

Screen layout (three plots shown; use one per channel):

```
┌──────────────┬───────────────────────────────────────────────────┐
│ controls     │ [====== time slider ======][window 5 min][ Live ] │
│ (18 em)      │ [x]Auto ┌───────────────────────────────────────┐ │
│              │   0.40  │ <Channel 1> (<unit>)  (1/N height)     │ │
│ Device: ...  │   ╪╪    │                                       │ │
│ <value 1>    │  -0.05  └───────────────────────────────────────┘ │
│ <value 2>    │ [x]Auto ┌───────────────────────────────────────┐ │
│ <value 3>    │ 101445  │ <Channel 2> (<unit>)                   │ │
│ ──────────── │   ╪╪    │                                       │ │
│ [Zero]       │ 101321  └───────────────────────────────────────┘ │
│ [Calibrate.] │ [x]Auto ┌───────────────────────────────────────┐ │
│ [Record]     │  23.26  │ <Channel 3> (<unit>)                   │ │
│ [Marker 3]   │   ╪╪    │                                       │ │
│ rec / export │  23.18  └───────────────────────────────────────┘ │
└──────────────┴───────────────────────────────────────────────────┘
```

- Left: `imgui.begin_child("controls", imgui.ImVec2(em(PANEL_WIDTH_EM), 0))` …
  `end_child()`, then `imgui.same_line()`, then right: `imgui.begin_child("plots")`
  (fills the rest). `PANEL_WIDTH_EM = 18` (font-relative, ~270 px on a normal screen;
  a fixed 260 px was half as wide as intended on a 200% high-DPI screen).
- Left panel contents (top to bottom, `gui/controls.py`; texts from pure functions):
  - "Device:" + status (Connecting... / Connected / Reconnecting... / Stopped),
    coloured (grey / green / orange / red).
  - Per value: the value with unit; below it in disabled text the context (zero,
    calibration `k = ...`, raw value, readings per sample), or a warning in orange
    (e.g. "not calibrated").
  - Every value shows `--` when there is no data **or the device is not connected**
    (an old value is never shown as live), and when it is unknown (NaN).
  - `imgui.separator()`
  - "Zero" button, full width (disabled when not connected and while measuring; text
    "Measuring zero..." then).
  - (optional) "Calibrate..." button, full width: opens the calibration dialog.
  - Record button: "Start recording" / "Stop recording"; red while recording.
  - "Marker N" button, full width (only while recording; shortcut **M**), see Markers.
  - While recording: elapsed time, number of samples written, file name.
    After stopping: "Recorded: <file>.sqlite", number of samples; or the error in red.
  - Export status: "Exporting to Excel...", "Saved: <file>.xlsx" (plus a note when
    averaged per second), or the error in red.
- Right panel:
  1. Time slider row (see below).
  2. The plots stacked (`PLOTS` in `gui/app.py`). Each height is
     `plot_height(avail, n, item_spacing.y)` = `(avail - (n-1) * spacing) / n - 1`,
     computed after the slider row. Found: `avail / n - 4` only fits two plots; with
     three it gave a scrollbar. Each plot has its y-axis column on the left
     (`y_axis_column`, then `same_line()`, then `time_plot`), inside
     `push_id(channel)` / `pop_id()`.
  3. A plot that is empty for a reason says why in its title (e.g. "Force (N): not
     calibrated" / "...: press Zero first"; `plot_title`, the text after `###` is the
     id so the plot keeps its state).
  The x-axes are not pixel-aligned when the y tick labels differ in width (accepted).

**Plots** (`time_plot(title, x, y, y_label, height, end, window_s, y_range, markers,
color) -> visible (min, max) | None`):
- `implot.begin_plot(title, imgui.ImVec2(-1, height), implot.Flags_.no_legend)` …
  `implot.end_plot()` (no legend: the title already names the channel).
- `implot.setup_axes("", y_label, 0, implot.AxisFlags_.auto_fit)` when `y_range` is
  None (Auto); otherwise no auto-fit and fixed y-limits (see Y-axis per plot).
- `implot.setup_axis_scale(implot.ImAxis_.x1, implot.Scale_.time)` → x-axis shows clock
  time; x values are Unix timestamps.
- `implot.setup_axis_limits(implot.ImAxis_.x1, end - window_s, end, imgui.Cond_.always)`
  → x-range fixed by the app, not by mouse panning.
- Only draw the visible part: `i0, i1 = np.searchsorted(x, [begin, end])`, then reduce
  it with `min_max_decimate()` to at most 2 points (min and max) per pixel column
  before `plot_line`. This keeps it fast with 5 h of data and keeps short peaks
  visible. NaN (gaps after a disconnect) is skipped when finding min/max; an all-NaN
  bucket stays NaN, so the gap stays visible.
- Once per frame: `implot.get_style().use_local_time = True`,
  `.use24_hour_clock = True`, `.use_iso8601 = True` (dates 2026-12-07; the default
  is US 12/7/26) and `.fit_padding = (0, 0.05)` (Auto y-axis: 5% room above and
  below, so peaks do not touch the frame).
- Line style (the default 1 px line was hard to see): `plot_line` with an
  `implot.Spec`, weight `PLOT_LINE_WEIGHT_EM = 0.15` × font size (~2 px normal, ~4 px
  at 200%), a bright colour per plot (light blue, light green, light red, ...; all
  distinct from the orange markers).
- **Window selector**: `slider_int` over fixed choices `config.plots.windows_s`
  (30 s … 5 h, default 5 min), labelled e.g. "window 2 h". `config.plots.history_s =
  6 h` kept in memory (≥ widest window).
- All GUI widths (left panel, window selector, Live button, y-axis column) are in
  multiples of the font size (`gui/util.py::em()`), so they scale on high-DPI screens.
- **Y-axis per plot**, in `gui/y_axis.py`: a column **left of each plot**
  (`y_axis_column`, same height as the plot): "Auto" checkbox, max value, a **vertical
  range slider with two handles** (`range_slider`, a custom widget: an
  `invisible_button` for the mouse plus draw-list drawing, since imgui has no
  two-handle slider), min value. State in `PlotView`, one per plot, independent.
  Auto (default) fits the visible data (`AxisFlags_.auto_fit`); manual uses
  `setup_axis_limits(y1, …, Cond_.always)` within the plot's `YAxisSettings(limits,
  step, min_span, fmt)` (`config.plots.*_axis`). **Limits = everything the device can
  report** (user's wish in Baro Pressure: no cap below the sensor's range).
  Switching to manual starts from the visible data range + 5% margin, rounded
  outwards to the step (`set_auto`). Clicking grabs the nearest handle
  (`pick_handle`); `drag_handle` keeps min at least `min_span` below max. While auto,
  the slider is disabled and shows the current data range. Rotated text is not
  supported by imgui, so the column is vertical but its labels are horizontal.

**Plot data in the GUI**: each frame, drain the `messages` queue with `get_nowait()`
until `queue.Empty` and append to `gui/history.py::SampleHistory`: numpy arrays (`t`
plus one per channel) with room for 2× capacity, compacted when full, so the valid
data is always one contiguous, sorted block (no per-frame conversion). Drop points
older than `now - history_s` with `drop_before()`. A status other than CONNECTED
appends one NaN row (`append_gap`), so the plot line breaks at an outage.

**Time slider** (`time_slider(state, now, oldest, window_s) -> SliderState`; the right
edge of the plots is `plot_end(state, now)`):
- State: `live: bool` (default `True`) and `end: float` (frozen right edge while
  looking back).
- Slider value is **seconds relative to now** (≤ 0), range
  `[-max_back, 0]` with `max_back = max(0, now - oldest_sample - window_s)`.
- Displayed value: `0` when live, otherwise `-(now - end)`. Because `end` is frozen,
  the "seconds back" number grows while the user is looking at history.
- Slider text: "LIVE", or a readable duration such as "2 h 15 min ago"
  (`format_duration`), passed as the format string without a `%` placeholder.
- On change: `live = value >= -1.0` (within 1 s of the right end counts as live);
  `end = now + value`.
- Row: time slider, `same_line()`, window selector, `same_line()`,
  `imgui.button("Live", imgui.ImVec2(-1, 0))` which sets `live = True`.
- Important: never put Unix timestamps in `slider_float`. It uses float32 (precision of
  ~2 minutes at current timestamps). That is why the slider works in relative seconds.
- Keep GUI functions thin: all math (slider, decimation, label layout, panel texts,
  plot heights) in pure functions with tests (`tests/test_gui_logic.py`,
  `tests/test_y_axis.py`).

### Markers (standard; user's decision in both projects)

- Button **"Marker N"** under the Record button, enabled only while recording; the
  **M** key does the same (not while the close popup is open, not while typing in a
  text field: `imgui.get_io().want_text_input`; not the spacebar, which in imgui also
  presses the focused button). N starts at **1 when the program starts** and counts
  on for the whole session, also across recordings (numbers are unique per session).
- A click sends `PlaceMarker(t=click time, number)` over `recording_commands` (same
  queue as Start/Stop, so the order is kept). The recorder writes the event
  `"marker N"` (`models.marker_text`) at the click time, only within [start, stop) of
  a running recording (otherwise logged and ignored). It therefore appears on the
  Excel **Events** sheet with date-time and elapsed seconds.
- The GUI keeps `(t, N)` in `GuiState.markers` (dropped with the 6 h history) and
  `time_plot(..., markers)` draws them in **all** plots: orange vertical lines
  (`implot.plot_inf_lines`) with "marker N" at the top (`implot.plot_text`). Labels go
  right of the line, left of it near the right edge (`marker_label_offset_x`), and
  move one row down when they would overlap (`layout_marker_labels`); both pure and
  tested.

### Zero and calibration

- **Zero** (tare): runtime state owned by the worker, starts unset (or 0), changes via
  a command, may change during a recording (event), **not** remembered between
  sessions (the user zeroes after every start). Pure, tested function.
- **Calibration from constants** (Pressure Monitor): named config values per channel
  (e.g. excitation voltage, sensitivity, correction), the formula in one pure function.
- **Calibration with known references** (optional; Baro Pressure, user's decisions):
  - A **floating window** "Calibration" (`gui/calibration_dialog.py`), opened with
    "Calibrate..." in the left panel, centred when it appears, opaque
    (`set_next_window_bg_alpha(1)`; found: floating windows are 94 % opaque by default
    and the plots showed through), movable, so the live plots stay visible. Contents:
    the procedure (numbered lines), zero + "Zero" button, live value, reference input
    + "Measure 3 s" (tooltip says why it is disabled), a progress bar, a table of the
    points (#, reference, raw change, value, residual, "remove"), the fit
    (`k = ...  R² = ...`), "Save calibration" and "Cancel" (discards the points); the
    X only hides it and keeps the points.
  - Each point = mean of the samples with `start <= t < start + 3 s`, computed in the
    GUI from `SampleHistory` by timestamp (pure, no I/O; correct even if the GUI was
    blocked meanwhile), minus the zero. Fewer than 80 % of the expected samples: the
    point is refused with a message. The same reference may be measured more than
    once. A new zero during a calibration removes the points (with a message).
  - Fit: least squares **through the origin** (after zeroing), residuals and R² shown
    so non-linearity is visible. Procedure: references spanning ~130 % of the expected
    range (interpolate, don't extrapolate), loaded **up and back down** (hysteresis),
    same position each time, measured value entered (targets need not be hit).
  - Save: `Control.set_calibration(fit)` → command → the worker uses it at once and
    publishes `CalibrationChanged`; in the acquisition process `CalibrationSaver`
    (wraps the message sink) writes `recordings/calibration.json`
    (`storage/calibration_file.py`; atomic via `.partial.json` + rename; readable
    `created_local`; NaN as null). An unwritable file is logged, the calibration is
    still used. `main` loads it at start (missing or broken: uncalibrated, logged).
    The calibration is copied into every recording's metadata.
  - Measured (Baro Pressure, fake device with a known slope): an up/down calibration
    finds the true slope within 1 %.

### Name, logo, shortcut, splash

- Name/author/owner/organisation/year as constants in `config.py`, used everywhere
  (`APP_NAME` = window title, `APP_ID` = command and log file name). Software made at
  work usually belongs to the employer: copyright to the organisation, "Developed by
  <name>" as credit.
- Logo (both apps): the **LETIS logo**, copied from `../Pressure_monitor/src/
  pressure_monitor/assets/` into `src/fsr_monitor/assets/` (shipped in the wheel):
  `app_settings/icon.png` is hello_imgui's window/taskbar icon; `letis.ico` is the
  desktop shortcut icon. (Pressure Monitor also has the source `letis-logo.svg/.png`
  and `splash-logo.png`; other sizes are made once with `uv run --with pillow`, not a
  dependency.)
- `use_app_assets()` before every `immapp.run`: `set_assets_folder(ours)` **plus**
  `add_assets_search_path(<imgui_bundle>/assets)`. Found: without the fallback
  hello_imgui loses its default font and uses a monospace font. Ours first, so our
  icon wins. Test that the icon files and imgui-bundle's `fonts/DroidSans.ttf` exist.
- **Desktop shortcut** (user's choice: a script run once per lab laptop):
  `powershell -ExecutionPolicy Bypass -File scripts\create_shortcut.ps1` (copy from
  Baro Pressure, change the names) makes "<APP_NAME>.lnk" on the Desktop (`-Folder`
  for elsewhere, e.g. a scratch folder to test it): target
  `.venv\Scripts\fsr-monitor-gui.exe` (no terminal window), "Start in" = the project folder
  (so the data folder, calibration and log are found), icon `letis.ico`. It stops with
  a message if the `.exe` is missing (`uv sync` first). Moving the project folder:
  run the script again.
- (optional) **Splash screen** (Pressure Monitor, `gui/splash.py`): its own short
  `immapp.run` (borderless, top-most, centred, white, `ini_disable`, ~2.5 s) **after**
  starting the acquisition process, so it connects meanwhile: logo, name, version,
  "Starting...", "Developed by ...", "© <year> <owner>". Layout as fractions of the
  window size; texts and timing as pure, tested functions.

### Preventing accidental closure and data loss

- Close confirmation popup on X / Alt+F4 (Yes/No, Escape = No, default No; extra
  warning while recording). Cancelling needs both flags reset: GLFW's "should close"
  (via `ctypes` and imgui-bundle's `glfw3.dll`, `hello_imgui.get_glfw_window_address()`)
  and `runner_params.app_shall_exit`. The popup is drawn at the top level of the frame.
  Decision logic is pure and tested (copy `gui/close_guard.py`).
- Log file in the data folder from **every** process (append, UTF-8); terminal
  handler only if `sys.stderr` exists (it is None under `pythonw`); an unwritable log
  file never stops the app. `main()` logs start (version, folder), unexpected errors
  (`log.exception`, re-raise) and closing.
- Not preventable: Task Manager, crash, power loss, Windows restarts. Data is still
  safe (at most the last commit interval lost; export afterwards with the command).

## Windows pitfalls (measured in the previous projects)

- `time.monotonic()` ticks every **15.6 ms** on Windows/Python 3.12: a 35 ms busy
  budget lasted 47 ms. Use `time.perf_counter()` for short durations and pacing.
- `Event.wait()` wakes in ~15.6 ms steps (a 20 ms wait became 31 ms); use
  `time.sleep()` for short waits.
- Dragging/resizing the window freezes all threads in the GUI process (GIL held in
  the modal loop): acquisition and recording belong in another process.
- After sleep, a process only notices the device is gone **on wake-up**; events are
  stamped then. Recording during sleep is impossible.
- Device drivers may keep a stale handle after unplug/sleep; reset the driver on close.
- USB-serial chips (Arduino Uno's 16U2) reset their serial line when the port is
  reconfigured: bytes in transit are lost. Configure once at open.
- hello_imgui names its settings file after the window title (`<Title>.ini` in the
  working folder; git-ignore `*.ini`).
- A uv venv built on Miniconda's Python breaks when Miniconda changes; use
  uv-managed Python.
- Git on Windows converts line endings; keep each file's own style (LF) when editing
  with scripts, or git shows the whole file as changed.

## Rules

- Full type hints; `uv run pyright` (strict) 0 errors; `uv run ruff check` clean;
  `uv run pytest` green. Pre-commit runs these on every commit.
- Every new piece of logic gets a test using the fake device or `tmp_path`.
  **Tests never require hardware.**
- Do not run anything against the real hardware unless the user explicitly asks.
- Inject time sources (clock functions) wherever behaviour depends on time.
- Keep GUI functions thin; computations live in pure, unit-tested functions.

## Tests to write (at least)

- Conversion/calibration for every channel, with and without zero; zero from N
  samples; calibration fit (through the origin, residuals, R²) on fake data with a
  known slope; calibration file (atomic write, load, broken file).
- Config validation (invalid values raise `ValueError`).
- Fake device: protocol conformance, deterministic with a seed, failure simulation.
- Real device class with a fake connection: settings passed, averaging (all lines
  since the previous read / within the time budget), open/read errors →
  `False`/`None`, other errors not hidden, reconnect, the factory is picklable and
  does not touch hardware. Serial: damaged lines rejected, start-up line handling,
  port settings never changed after open (fake `serial.Serial`).
- AcquisitionWorker with a failing fake: `RECONNECTING` and back to `CONNECTED`; the
  loop keeps running; small delays caught up without loss; big ones skipped;
  timestamps not shifted by a slow `read()`.
- AcquisitionProcess (real child process, fake device): measures, handles commands,
  records, stops cleanly (also while recording); **no samples lost while the GUI does
  not read the queue**; stops when the parent process is gone.
- File naming; database (WAL active, batches, metadata, NULL for unknown values,
  read back).
- Recorder: start → write → stop → closed; disconnect logs an event and continues;
  exact [start, stop) whatever the order of commands and samples; zero/calibration
  changes as events; markers only within [start, stop); write errors reported not
  raised; sleep prevention only while recording.
- Excel: header, row count, values, empty cells for unknown values, sheet splitting
  (small row limit), metadata and events sheets, no overwrite by default, not a
  recording → error and no file, a crashed (unclosed) recording exports; one row per
  second for long recordings (24 h boundary both ways, `--full`, mean/min/max/count,
  gaps).
- Background exporter (also in a real process); `finished_recordings()`; export
  command (files, folders, skip, bad file, exit codes).
- GUI logic: slider math, `SampleHistory` (append, gaps, drop, compaction),
  `min_max_decimate` keeps peaks, plot heights, panel texts, y-axis (auto/manual,
  geometry, handles), markers (numbering, label layout), close guard decisions,
  calibration dialog logic, splash texts/timing, assets present.
- Logging: file written and appended; no terminal handler under `pythonw`; an
  unwritable log file does not stop the app. Tests that start processes pass
  `data_dir=tmp_path`.

## Implementation order

1. Project setup: uv, managed Python, dependencies, strict Pyright, Ruff, pre-commit,
   package layout, `.gitignore`.
2. `config.py`, `models.py`, `calibration.py`, `devices/base.py`, `devices/fake.py`
   + tests.
3. `workers/acquisition.py` with reconnect + tests (fake device).
4. GUI with the standard layout (above), running on the fake device; separate
   acquisition process.
5. (optional) Calibration dialog, before recording so the converted plot works early.
6. `storage/` + `workers/recorder.py` + Record button + markers into the recording +
   close confirmation + tests.
7. `storage/excel.py` + `workers/exporter.py` + export on stop + export command + tests.
8. Real device class (+ firmware, if any) + `scripts/check_arduino.py` (rate,
   readings, noise, unreadable data, `--watch` for unplug/replug with the real
   worker); the user tests on the hardware, then calibrates.
9. Desktop shortcut (`scripts/create_shortcut.ps1`, LETIS icon). Lab checklist (user):
   unplug/replug, sleep/lid close and reopen, a long recording, calibration against a
   known reference. Lab laptop: sleep "Never", lid "Do nothing" (plugged in), USB
   selective suspend off, Windows Update active hours.
10. README (written only now; for lab users first, then the maintainer), CHANGELOG,
    version 1.0.0, tag `v1.0.0`, GitHub release.

## Releases

- Version in `pyproject.toml`; the app reads it with `importlib.metadata` (splash,
  recording metadata). `uv version <x.y.z>` updates `uv.lock` and reinstalls.
- `CHANGELOG.md` newest first, one section per version with its date (the release
  day). `README.md` kept in step with features. README contents (both apps): what it
  measures and how; using the app (every measurement, calibration, plots, things to
  know: unplugging, sleep, closing); installation and updating (clone,
  `git checkout v<x.y.z>`, `uv python install 3.12`, `uv sync --locked`, shortcut);
  hardware and firmware; files (data folder, Excel layout, exporting by hand,
  reading a `.sqlite` in Python); troubleshooting table; for the maintainer.
- Release = annotated tag `v<x.y.z>` on `main`, pushed (`git push origin v<x.y.z>`),
  + GitHub release (private repository) made by the user in the browser: Releases →
  Draft a new release → the tag → title "<APP_NAME> <x.y.z>" → the CHANGELOG section
  plus the installation commands → Publish. A tag alone does not appear under
  Releases, only under Tags.
- Lab laptops install a tag: `git checkout v<x.y.z>`, `uv sync --locked`.

## FSR Monitor specifics

- Hardware: Arduino Uno R3 (16 MHz, 10-bit ADC, reference = 5 V supply). FSR from 5 V
  to A0, R_fix = 10 kΩ from A0 to GND (user, 2026-12-08). FSR model: not known yet.
- Serial: 500000 baud (exact for the Uno's 16 MHz clock), port found by USB vendor id
  unless set in config. Reuse Baro Pressure's `devices/arduino.py` (streaming device,
  start-up line, damaged-line rejection, never reconfigure an open port).
- Firmware (own, minimal, as in Baro Pressure): read A0 and send each raw value
  (0–1023) as one text line; `#` lines are messages (start-up line with version and
  settings). Damaged line = not an integer in 0–1023 (what the 10-bit ADC can hold).
- Channels: A0 raw (ADC counts, stored), voltage (V), FSR resistance (Ω; NaN at
  raw = 0). Force (N) via calibration later.
- Sample rate: 20 Hz (default of both previous apps), mean of all lines per period.
- Conversion (`calibration.py`, settings in `config.FsrCircuit`):
  `V = count / 1024 * 5 V` (nominal supply; only for display) and
  `R_fsr = R_fix * (1024 / count - 1)` (independent of the supply). Mean count 0 =
  not pressed = resistance NaN. A tiny mean count (one reading of 1 among 50 zeros)
  gives a huge but finite resistance (~500 MΩ): to be handled in the plots (step 4).
- Note: the AVR ADC rounds down (count = floor(1024 V / Vref)), so a mean count is
  on average 0.5 too low; negligible at high counts (0.07 % at 700), ~5 % in
  resistance at count 10. Not corrected (the raw count is stored; can be added
  later if the calibration shows it matters).
- No Zero (tare) yet (step 2 decision): voltage and resistance have a natural zero;
  a zero only matters for force and comes with the force calibration.
- Acquisition worker (step 3): copied from Baro Pressure, without commands (no zero
  or calibration yet; the command queue comes back with the force calibration).
  Measured (fake device, worker in a thread, 10 s): 20.00 samples/s, timestamp gaps
  49.2–50.8 ms, 1.7 % of one CPU core (includes the fake's 1000 noisy readings/s).
- Plots (user's decision, step 4): **Voltage (V)** and **Conductance (µS)**, both
  linear. Conductance `G = count / ((1024 - count) * R_fix)` is 0 when not pressed
  (no gaps, no infinities) and roughly proportional to force; it is stored in every
  `Sample` (`conductance_us`). Left panel: voltage (+ raw count and readings),
  resistance (Ω/kΩ/MΩ; "not pressed (open circuit)" when the count is 0),
  conductance. Y-axis slider limits: voltage 0–5 V, conductance 0–102400 µS (count
  1023 with 10 kΩ; typical use is 0 to a few hundred µS, so a manual range sits at
  the bottom of the slider).
- Firmware (step 8, `firmware/fsr_monitor/fsr_monitor.ino`, version 1; user's
  decision: fixed **1000 readings/s**, timed with `micros()`, schedule advances by
  one period): `analogRead(A0)` (reference AVcc = default) and `Serial.println` of
  the count; start-up line `# fsr_monitor firmware 1: A0 every 1000 us, ...`. A line
  takes 0.12 ms at 500000 baud, so the link is ~12 % busy. Expected: ~50 raw
  readings per 20 Hz sample.
- Real device (`devices/arduino.py`): Baro Pressure's serial code; parser accepts
  only the digits of a whole number 0–1023 (`parse_reading`), rejects everything
  else. No "above specified range" warning (the ADC cannot exceed 1023).
  `fsr-monitor` without `--fake` uses it.
- `scripts/check_arduino.py`: ports; raw stream with the FSR untouched (rate,
  unreadable lines, counts; 0 expected at rest); 20 Hz samples while the user
  presses (readings per sample, noise, range in V/kΩ/µS, time in `read()`);
  `--watch SECONDS` unplug/replug with the real worker.
- First hardware run (2026-12-08, Uno on COM9, VID 2341):
  - Measured: 994–1003 raw readings/s, 50 per sample (41–62), 0 unreadable lines,
    `read()` 0.1–1.3 ms. Unplug noticed within 0.5 s (ClearCommError →
    RECONNECTING), logged once per outage, back at 20 samples/s after replug.
  - Found: with the FSR untouched A0 read 0 (39 %), 1023 (21 %) and everything in
    between (sd 429 counts); pressed samples never reached 0 and jumped ~73 counts
    between samples; max 1022 counts = 20 Ω, impossible for an FSR. A0 floats: the
    10 kΩ to GND was not connected. Asked the user to check the wiring.
    `check_arduino.py` now prints a wiring verdict (untouched: >1 % of readings
    above 2 counts = floating).
  - Found: the script's first rate (840/s) counted from an old reading waiting in
    the port, so the Uno's 1.6 s restart was in the duration; now it counts from
    the first reading after the start-up line.
- Second hardware run (2026-12-08, wiring fixed): 999.1 raw readings/s, 0
  unreadable lines; untouched: all 9991 readings exactly 0 (no noise at rest).
  Pressed by hand: max 370 counts = 1.81 V = 17.7 kΩ = 57 µS; lightest touch
  0.5 counts (20 MΩ); 49.9 readings per sample (29–69: PC timing of the sample
  boundary, mean exact); `read()` 0.1–2.8 ms. Noise per sample not yet measured
  (needs a constant weight, not a hand). Hand presses use only ~1/3 of the ADC
  range: a larger fixed resistor would give more resolution at light force;
  decide with the FSR model and force range (calibration).
- Desktop shortcut (step 9): `scripts/create_shortcut.ps1` (from Baro Pressure,
  names changed) → "FSR Monitor.lnk": target `.venv\Scripts\fsr-monitor-gui.exe`,
  Start in = project folder, icon `src\fsr_monitor\assets\letis.ico`. Tested
  with `-Folder` into a scratch folder (target, start-in and icon checked). Lab
  checklist (user): unplug/replug in the app, sleep/lid close and reopen, a long
  (~3 h) recording, laptop power settings.
- Step 5 (calibration dialog) skipped for now: force comes later (user's decision).
- Recording (step 6): `samples` columns `t_unix, t_elapsed, adc_counts, n_raw,
  voltage_v, resistance_ohm, conductance_us` (NaN → NULL). Metadata: start time,
  rate, version, the circuit (`fixed_resistor_ohm`, `supply_voltage_v`, `adc_steps`)
  and the three formulas as text. Events: start/stop, device status, markers (no
  zero/calibration events yet). Measured (fake device, 10 s recording through the
  GUI with two M presses): 206 samples, 20.00/s, gaps 49.1–50.9 ms, resistance NULL
  in exactly the 33 samples with count 0, markers at the press times, closed
  cleanly on app exit (WAL checkpointed).
- Excel (step 7): "Data" = Date-time, Elapsed, Voltage (V), Resistance (Ω; empty
  when not pressed), Conductance (µS), ADC (counts), Raw readings. Longer than one
  day (standard; experiments last ~3 h, user 2026-12-08, so every sample): one row per second with mean/
  min/max of voltage and conductance, mean ADC count, samples (no resistance: a
  mean of resistances with gaps means little; use 1/conductance). Measured
  (synthetic fake-FSR data): 3 h = 216,000 samples → `.sqlite` 8.9 MB, `.xlsx`
  8.9 MB, one sheet, export 32 s; 3 days = 5.18 M samples → `.sqlite` 216 MB,
  averaged 259,200 rows, `.xlsx` 10.7 MB, export 94 s. Checked in the GUI: Stop →
  "Saved: <file>.xlsx" appears by itself.
- Found: a scratch script named `inspect.py` next to a script shadowed Python's
  `inspect` module (Python puts the script's folder first on the path). Never name
  helper scripts after standard modules.
- Fake device (`devices/fake.py`): a smooth 4 s press every 10 s up to 10 N, 0 in
  between; true conductance `G = 2e-5 S * F^1.1` (1 N → 50 kΩ, 10 N → ~4 kΩ), whole
  counts rounded down with 0.5 count noise, 1000 raw readings/s.

## Open questions (ask the user when you reach them)

- FSR model (e.g. Interlink 402) and expected force range? (axis ranges, calibration
  references, whether 10 kΩ is a good divider value)
- Calibration fit for force (step 5 or later): which model (e.g. power law
  F = a·G^b, or a polynomial in G)?
