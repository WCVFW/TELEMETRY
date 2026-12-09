# Real-Time Telemetry Visual Analytics Engine

A monitoring system that collects CPU, memory, request latency and error-count metrics every
second, detects anomalies with a **Rolling Z-Score**, stores everything in **DuckDB**, and shows
it on a live **Apache ECharts** dashboard. Long history ranges are reduced on the server with
**LTTB downsampling**, so a 24-hour view loads as 58 KB instead of 7.4 MB and still keeps every spike.

![Dashboard, live view](docs/dashboard.png)

## Features

- **Telemetry simulator**: realistic metrics every second, adjustable rate, spike injection
  (press ENTER, or automatic), and fast backfill of past hours.
- **FastAPI backend**: REST API to receive metrics and query history, plus a WebSocket that
  pushes every new reading to the dashboard. Interactive API docs at `/docs`.
- **DuckDB storage**: every reading is saved, with time-range queries for any period.
- **LTTB downsampling**: server-side, NumPy, configurable target (250 to 2,000 points per chart).
- **Rolling Z-Score anomaly detection**: one moving window per metric, noise floor, clipped
  window update, threshold chosen from measured results.
- **Dashboard**: live charts, red anomaly markers, value cards, recent-anomaly table, time range
  picker (Live / 5 min / 1 hour / 24 hours / Custom), LTTB on/off switch, light and dark theme.
- **Performance check**: an API benchmark script and an in-browser benchmark page (payload size,
  response time, render time, chart FPS).
- **38 automated tests** (pytest).

## Quick start

Requires **Python 3.10 or newer**.

```
cd Telemetry-engine-
python run.py
```

`run.py` installs missing libraries, starts the server, creates 2 hours of history on the first
run, opens the dashboard in the browser and starts the simulator.

- Press **ENTER** in that window to inject a spike on a random metric (or type `cpu`, `memory`,
  `latency` or `errors` and press ENTER).
- Press **Ctrl+C** to stop everything.

| Page | Address |
|---|---|
| Dashboard | http://127.0.0.1:8000 |
| Dashboard opened on the 24-hour view | http://127.0.0.1:8000/?range=86400 |
| Benchmark page | http://127.0.0.1:8000/benchmark |
| API documentation (try every endpoint) | http://127.0.0.1:8000/docs |

Useful options:

```
python run.py --backfill 24        # create 24 hours of history first (for the 24-hour view and the benchmark)
python run.py --spike-every 60     # automatic spike about every 60 seconds
python run.py --interval 0.5       # send readings twice per second
```

If port 8000 is busy, `run.py` picks 8001, 8002 or 8003 and prints the address.

## Manual setup (step by step)

```
python -m venv .venv
.venv\Scripts\activate                # Windows   (Linux / macOS: source .venv/bin/activate)
pip install -r requirements-dev.txt

python -m uvicorn app.main:app --port 8000          # terminal 1: backend
python simulator.py --backfill 2                    # terminal 2: 2 h of history, then live data
```

Simulator options:

```
python simulator.py --interval 0.5           # rate: one reading every 0.5 s
python simulator.py --spike-every 45         # automatic spikes
python simulator.py --spike-len 5            # each spike lasts 5 readings
python simulator.py --backfill 24 --no-live  # only create 24 h of history, then exit
python simulator.py --seed 7                 # same seed = same data
```

## Project structure

```
Telemetry-engine-/
├── app/
│   ├── main.py            FastAPI app: endpoints, WebSocket, start-up
│   ├── config.py          settings (TELEMETRY_* environment variables), metrics, noise floors
│   ├── schemas.py         request / response models
│   ├── storage.py         DuckDB storage
│   ├── lttb.py            LTTB downsampling
│   ├── anomaly.py         Rolling Z-Score detector
│   └── realtime.py        WebSocket connection manager
├── static/
│   ├── index.html         dashboard
│   ├── benchmark.html     in-browser benchmark
│   ├── css/dashboard.css
│   ├── js/dashboard.js
│   ├── js/benchmark.js
│   └── vendor/echarts.min.js   (local copy, works offline)
├── tests/                 pytest tests (LTTB, detector, storage, API, WebSocket)
├── docs/                  architecture.md, architecture diagram, screenshots
├── results/               benchmark and detector evaluation results
├── simulator.py           telemetry simulator
├── benchmark.py           raw vs LTTB API benchmark
├── evaluate_detector.py   detector recall / false alarm evaluation
├── run.py                 one-command launcher
└── requirements.txt
```

The design, data flow and the reasons behind each choice are in
[docs/architecture.md](docs/architecture.md).

## API

| Method | Path | Description |
|---|---|---|
| POST | `/metrics` | One reading `{"metric": "cpu", "value": 42.5, "timestamp": 1765280000}` or a list of readings. `timestamp` is optional. `?broadcast=false` stores without pushing to dashboards. |
| GET | `/history` | `metric`, `start`, `end` (Unix seconds), `max_points` (default 500), `downsample` (default true). Returns points, anomalies, raw and returned counts, server time. |
| GET | `/latest` | Last readings of one metric. |
| GET | `/anomalies/recent` | Newest anomalies of all metrics. |
| GET | `/stats` | Counts, anomalies and last value per metric. |
| GET | `/config` | Metrics, units and detector settings. |
| GET | `/health` | Liveness check. |
| WS | `/ws` | Pushes `{"type": "readings", "data": [...]}` for every new reading. |

Example:

```
curl -X POST http://127.0.0.1:8000/metrics -H "Content-Type: application/json" -d "{\"metric\": \"latency\", \"value\": 950}"
curl "http://127.0.0.1:8000/history?metric=latency&max_points=200"
```

## How the two algorithms work

**LTTB (Largest-Triangle-Three-Buckets).** The first and last points are kept. The rest are split
into equal buckets, one per output point. From each bucket the algorithm keeps the point that forms
the largest triangle with the point kept from the previous bucket and the average of the next
bucket. Peaks and dips make large triangles, so they survive. Runs in O(n): 1 ms for 3,600 points
and 10 ms for 86,400 points on the development machine.

**Rolling Z-Score.** For each new value x of a metric, the mean μ and standard deviation σ of the
last 60 values of that metric give z = (x − μ) / σ. If |z| > 4 the value is an anomaly. Two
refinements, both measured in `results/detector_evaluation.md`:

- a per-metric noise floor for σ, so a quiet window does not turn a normal small change into a
  huge z-score;
- an anomaly enters the window clipped to μ ± 4σ, so one spike cannot hide the next one.

## Results

API benchmark (`python benchmark.py`, 24 hours of data, 4 metrics, median of 10 requests):

| Time range | Data | Points sent (4 charts) | Payload size | Response time (ms) |
|---|---|---|---|---|
| Last 5 minutes | Raw | 956 | 21.5 KB | 81 |
| Last 5 minutes | LTTB (500 / chart) | 960 | 21.6 KB | 79 |
| Last 1 hour | Raw | 14,160 | 311.8 KB | 132 |
| Last 1 hour | LTTB (500 / chart) | 2,000 | 45.5 KB | 117 |
| Last 24 hours | Raw | 345,360 | 7.40 MB | 637 |
| Last 24 hours | LTTB (500 / chart) | 2,000 | 58.4 KB | 242 |

For 24 hours the payload is **130× smaller** and the response **2.6× faster**. For 5 minutes
there are fewer points than the target, so LTTB sends everything and the rows are the same.
Measured on Windows 11, Python 3.12, with the live simulator running at the same time. Full table:
[results/benchmark_api.md](results/benchmark_api.md).

Detector evaluation (`python evaluate_detector.py`, 24 hours, a spike about every 10 minutes):

| Threshold k | Spike readings caught | False alarms per hour | Precision |
|---|---|---|---|
| 3 | 418 / 418 | 42.2 | 29.2% |
| 3.5 | 418 / 418 | 13.0 | 57.2% |
| **4 (used)** | **418 / 418** | **2.8** | **86.0%** |
| 4.5 | 418 / 418 | 0.8 | 95.4% |

**Chart FPS and render time** are measured in the browser. Start the server with 24 hours of
history (`python run.py --backfill 24`), open http://127.0.0.1:8000/benchmark, keep the tab
visible and press **Run benchmark**. Use **Copy as Markdown** to paste the table into the report.

## Tests

```
pip install -r requirements-dev.txt
python -m pytest
```

38 tests cover LTTB (size, endpoints, spikes kept), the detector (warm-up, spikes, false alarm
rate, noise floor, back-to-back spikes, level shifts), storage, every API endpoint and the WebSocket.

## Configuration

| Environment variable | Default | Meaning |
|---|---|---|
| `TELEMETRY_DB_PATH` | `data/telemetry.duckdb` | Database file |
| `TELEMETRY_ZSCORE_WINDOW` | 60 | Readings in the moving window |
| `TELEMETRY_ZSCORE_THRESHOLD` | 4.0 | Anomaly when \|z\| is above this |
| `TELEMETRY_ZSCORE_MIN_SAMPLES` | 20 | Readings needed before judging |
| `TELEMETRY_MAX_POINTS` | 500 | Default LTTB target per chart |

To start with an empty database, stop the server and delete the `data` folder.

## Scope

Included: everything in the basic model of the project proposal. Not included (possible future
work): Isolation Forest model, Kafka or another message queue, login and user management, cloud
deployment.

## Tech stack

Python · FastAPI · Uvicorn · WebSocket · DuckDB · NumPy · pandas · HTML · CSS · JavaScript · Apache ECharts 5.6 · pytest
