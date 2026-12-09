# Real-Time Telemetry Visual Analytics Engine

A monitoring system that collects CPU, memory, request latency and error-count metrics every second,
detects anomalies with a Rolling Z-Score, stores everything in DuckDB, and shows it on a live
Apache ECharts dashboard. Long history ranges are reduced on the server with LTTB downsampling.

## Contents

| Path | Description |
|---|---|
| [Telemetry-engine-/](Telemetry-engine-/) | Source code: FastAPI backend, simulator, dashboard, tests ([README](Telemetry-engine-/README.md)) |
| [Telemetry_Analytics_Engine_Project_Explanation.pdf](Telemetry_Analytics_Engine_Project_Explanation.pdf) | Full project explanation document (PDF) |
| [Telemetry_Analytics_Engine_Project_Explanation.docx](Telemetry_Analytics_Engine_Project_Explanation.docx) | Same document (Word) |
| [Telemetry_Engine_Installation_and_Run_Guide.pdf](Telemetry_Engine_Installation_and_Run_Guide.pdf) | One-page installation and run guide (also as [.docx](Telemetry_Engine_Installation_and_Run_Guide.docx)) |

## Quick start

```
cd Telemetry-engine-
python run.py
```

Then open http://127.0.0.1:8000.

![Dashboard](Telemetry-engine-/docs/dashboard.png)
