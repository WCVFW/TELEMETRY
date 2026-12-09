# Architecture

![System architecture](architecture.png)

```mermaid
flowchart LR
    SIM["Telemetry Simulator<br/>simulator.py"] -- "POST /metrics<br/>(JSON batch every second)" --> API
    subgraph BACKEND["FastAPI backend (app/)"]
        API["main.py<br/>REST + WebSocket"] --> Z["anomaly.py<br/>Rolling Z-Score"]
        API --> L["lttb.py<br/>LTTB downsampling"]
        API --> WS["realtime.py<br/>WebSocket manager"]
    end
    API -- "insert / time-range query" --> DB[("DuckDB<br/>data/telemetry.duckdb")]
    WS -- "push every new reading" --> UI["Dashboard<br/>static/ (HTML + ECharts)"]
    UI -- "GET /history" --> API
```

## Data flow

**Live path (every second)**

1. The simulator creates one reading per metric (CPU %, memory %, latency ms, error count) and
   sends the four together in one `POST /metrics` request.
2. The backend scores each reading with the Rolling Z-Score detector of its metric
   (`app/anomaly.py`). The result is a z-score and an anomaly flag.
3. The readings, with their z-score and flag, are stored in DuckDB in one bulk insert
   (`app/storage.py`).
4. The same readings are pushed to every open dashboard over the WebSocket (`app/realtime.py`).
5. The dashboard appends the points to its charts, updates the value cards and, for an
   anomaly, adds a red marker, a table row and a short notification.

**History path (when a time range is chosen)**

1. The dashboard calls `GET /history?metric=…&start=…&end=…` once per metric.
2. The backend reads the rows for that range from DuckDB as NumPy arrays.
3. If there are more points than the target (500 by default), LTTB keeps the 500 that best
   preserve the shape of the line (`app/lttb.py`).
4. All anomalies in the range are returned separately and are never downsampled, so no red
   marker is lost.

## Module overview

| File | Responsibility |
|---|---|
| `app/config.py` | Settings (window, threshold, database path, point target), metric names and units, noise floors. Every setting can be changed with a `TELEMETRY_*` environment variable. |
| `app/schemas.py` | Pydantic models that validate requests and describe responses (used for `/docs`). |
| `app/storage.py` | DuckDB table, bulk insert, time-range queries, anomaly queries, summary statistics. |
| `app/lttb.py` | Largest-Triangle-Three-Buckets downsampling (NumPy). |
| `app/anomaly.py` | Rolling Z-Score detector with one moving window per metric. |
| `app/realtime.py` | Keeps the list of open WebSocket connections and broadcasts messages. |
| `app/main.py` | FastAPI application: endpoints, start-up (open database, warm up detector windows) and static pages. |
| `simulator.py` | Realistic metric generator with rate control, spike injection and fast history backfill. |
| `static/` | Dashboard (`index.html`, `js/dashboard.js`), benchmark page, styles and a local copy of ECharts. |
| `benchmark.py` | API benchmark: raw vs LTTB payload size and response time. |
| `evaluate_detector.py` | Measures detector recall and false alarms on data with known spikes. |
| `run.py` | Starts everything with one command. |

## Database table

```sql
CREATE TABLE metrics (
    ts      DOUBLE  NOT NULL,   -- Unix time in seconds
    metric  VARCHAR NOT NULL,   -- cpu / memory / latency / errors
    value   DOUBLE  NOT NULL,
    zscore  DOUBLE  NOT NULL,   -- rolling Z-score when the reading arrived
    anomaly BOOLEAN NOT NULL
);
```

One row per reading (long format), so a new metric needs no change to the table.

## Design decisions

| Decision | Reason |
|---|---|
| Downsample on the server, not in the browser | The point of LTTB here is to send less data. Reducing in the browser would still transfer every point. |
| Return anomalies separately from the line | LTTB can drop a point that was flagged. Sending anomalies as their own list keeps every red marker. |
| Score readings when they arrive and store the result | Each reading is scored once. History queries only read the flag instead of recomputing it. |
| Add an anomaly to the window clipped to mean ± k·σ | A 900 ms spike would otherwise stay in the 60-second window, inflate σ and hide the next spike. Measured effect: recall rose from 78.6% to 100% when spikes come every ~40 s, with no extra false alarms. A real lasting change of level is still adopted after about 20 readings. |
| Per-metric noise floor for σ | A quiet window (for example errors = 0 for a minute) has σ close to 0, so one normal error would score a huge z. The floor removed 98% of false alarms on the error metric. |
| Threshold k = 4 | Chosen from `results/detector_evaluation.md`: all 418 spike readings caught, 2.8 false alarms per hour (k = 3 gives 42 per hour). |
| Bulk insert through a DataFrame | DuckDB is column-oriented; inserting a batch in one statement is far faster than one `INSERT` per row. The 24-hour backfill (345,600 readings) takes under a minute. |
| One DuckDB cursor per operation | DuckDB's recommended way to use one database from several threads (FastAPI runs blocking work in a thread pool). |
| WebSocket push instead of polling | The dashboard gets each reading as soon as it is stored, with no repeated requests. |
| ECharts stored locally in `static/vendor` | The dashboard works without internet, for example in a college lab. |
