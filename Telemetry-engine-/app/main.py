"""Backend module (FastAPI).

Endpoints
    POST /metrics            receive one reading or a list of readings
    GET  /history            readings of one metric for a time range (LTTB downsampled)
    GET  /latest             last readings of one metric
    GET  /anomalies/recent   newest anomalies of all metrics
    GET  /stats              counts, last values and server info
    GET  /config             metrics, units and detection settings (used by the dashboard)
    GET  /health             liveness check
    WS   /ws                 live stream of every new reading
    GET  /                   dashboard
    GET  /benchmark          in-browser performance benchmark page
"""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import Optional, Union

import numpy as np
from fastapi import Body, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .anomaly import RollingZScore
from .config import BASE_DIR, METRICS, MIN_STD, Settings, get_settings
from .lttb import lttb_indices
from .realtime import ConnectionManager
from .schemas import HistoryOut, IngestResult, ReadingIn, ReadingOut
from .storage import Store

log = logging.getLogger("telemetry")
STATIC_DIR = BASE_DIR / "static"

# Batches bigger than this (for example a history backfill) are stored but not echoed back
# in the response or pushed to the dashboards one by one.
ECHO_LIMIT = 200


def create_app(settings: Optional[Settings] = None, *, gzip: bool = False) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = Store(settings.db_path)
        detector = RollingZScore(settings.zscore_window, settings.zscore_threshold, settings.zscore_min_samples,
                                 MIN_STD)
        for metric in METRICS:  # continue where the last run stopped
            detector.warm_up(metric, store.last_values(metric, settings.zscore_window))
        app.state.store = store
        app.state.detector = detector
        app.state.ws = ConnectionManager()
        app.state.started = time.time()
        log.info("database: %s (%d readings stored)", settings.db_path, store.count())
        yield
        store.close()

    app = FastAPI(
        title="Real-Time Telemetry Visual Analytics Engine",
        version=__version__,
        description="Receives telemetry, detects anomalies with a rolling Z-score, stores everything in DuckDB "
        "and serves LTTB-downsampled history to a live ECharts dashboard.",
        lifespan=lifespan,
    )
    if gzip:
        app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # ------------------------------------------------------------------ ingest
    def _ingest(store: Store, detector: RollingZScore, readings: list[ReadingIn]) -> list[ReadingOut]:
        now = time.time()
        out: list[ReadingOut] = []
        # Score in time order, so the rolling window sees values in the order they happened.
        for r in sorted(readings, key=lambda r: r.timestamp or now):
            score = detector.score(r.metric, r.value)
            out.append(ReadingOut(ts=r.timestamp or now, metric=r.metric, value=r.value,
                                  zscore=round(score.zscore, 3), anomaly=score.anomaly))
        store.insert_many([(o.ts, o.metric, o.value, o.zscore, o.anomaly) for o in out])
        return out

    @app.post("/metrics", response_model=IngestResult, tags=["ingest"])
    async def receive_metrics(
        request: Request,
        payload: Union[ReadingIn, list[ReadingIn]] = Body(...),
        broadcast: bool = Query(True, description="Push the readings to open dashboards"),
    ):
        readings = payload if isinstance(payload, list) else [payload]
        if not readings:
            raise HTTPException(400, "no readings sent")
        if len(readings) > settings.max_batch_size:
            raise HTTPException(413, f"at most {settings.max_batch_size} readings per request")

        state = request.app.state
        out = await run_in_threadpool(_ingest, state.store, state.detector, readings)
        anomalies = sum(o.anomaly for o in out)

        small = len(out) <= ECHO_LIMIT
        if broadcast and small:
            await state.ws.broadcast({"type": "readings", "data": [o.model_dump() for o in out]})
        return IngestResult(accepted=len(out), anomalies=anomalies, readings=out if small else [])

    # ------------------------------------------------------------------ query
    def _check_metric(metric: str) -> str:
        metric = metric.lower()
        if metric not in METRICS:
            raise HTTPException(400, f"metric must be one of {list(METRICS)}")
        return metric

    @app.get("/history", response_model=HistoryOut, tags=["query"])
    async def history(
        request: Request,
        metric: str = Query(..., examples=["cpu"]),
        start: Optional[float] = Query(None, description="Unix seconds. Default: end - 5 minutes"),
        end: Optional[float] = Query(None, description="Unix seconds. Default: now"),
        max_points: Optional[int] = Query(None, ge=3, le=100_000, description="LTTB target (default from settings)"),
        downsample: bool = Query(True, description="false = return every stored point (raw)"),
    ):
        metric = _check_metric(metric)
        end = time.time() if end is None else end
        start = end - 300 if start is None else start
        if start >= end:
            raise HTTPException(400, "start must be before end")
        target = max_points or settings.default_max_points
        store: Store = request.app.state.store

        def work():
            t0 = time.perf_counter()
            ts, values = store.history(metric, start, end)
            raw = int(ts.size)
            reduced = downsample and raw > target
            if reduced:
                idx = lttb_indices(ts, values, target)
                ts, values = ts[idx], values[idx]
            points = np.column_stack((np.round(ts, 3), np.round(values, 3))).tolist() if ts.size else []
            anomalies = [[round(t, 3), round(v, 3), round(z, 2)]
                         for t, v, z in store.anomalies(metric, start, end, settings.max_anomalies_returned)]
            ms = (time.perf_counter() - t0) * 1000
            return raw, reduced, points, anomalies, ms

        raw, reduced, points, anomalies, ms = await run_in_threadpool(work)
        return HistoryOut(metric=metric, start=start, end=end, raw_count=raw, returned_count=len(points),
                          downsampled=reduced, query_ms=round(ms, 2), points=points, anomalies=anomalies)

    @app.get("/latest", response_model=list[ReadingOut], tags=["query"])
    async def latest(request: Request, metric: str, limit: int = Query(10, ge=1, le=1000)):
        metric = _check_metric(metric)
        rows = await run_in_threadpool(request.app.state.store.latest, metric, limit)
        return [ReadingOut(ts=t, metric=m, value=v, zscore=z, anomaly=a) for t, m, v, z, a in rows]

    @app.get("/anomalies/recent", tags=["query"])
    async def recent_anomalies(request: Request, limit: int = Query(20, ge=1, le=500)):
        rows = await run_in_threadpool(request.app.state.store.recent_anomalies, limit)
        return [{"ts": t, "metric": m, "value": v, "zscore": z} for t, m, v, z in rows]

    # ------------------------------------------------------------------ info
    @app.get("/stats", tags=["info"])
    async def stats(request: Request):
        state = request.app.state
        summary = await run_in_threadpool(state.store.summary)
        return {
            "total_readings": sum(s["count"] for s in summary.values()),
            "total_anomalies": sum(s["anomalies"] for s in summary.values()),
            "metrics": summary,
            "dashboards_connected": state.ws.count,
            "uptime_s": round(time.time() - state.started, 1),
        }

    @app.get("/config", tags=["info"])
    async def config():
        return {
            "version": __version__,
            "metrics": [{"key": k, "label": label, "unit": unit} for k, (label, unit) in METRICS.items()],
            "zscore": {"window": settings.zscore_window, "threshold": settings.zscore_threshold,
                       "min_samples": settings.zscore_min_samples, "min_std": MIN_STD},
            "default_max_points": settings.default_max_points,
        }

    @app.get("/health", tags=["info"])
    async def health(request: Request):
        count = await run_in_threadpool(request.app.state.store.count)
        return {"status": "ok", "app": "telemetry-engine", "version": __version__, "stored_readings": count}

    # ------------------------------------------------------------------ live
    @app.websocket("/ws")
    async def live(ws: WebSocket):
        manager: ConnectionManager = ws.app.state.ws
        await manager.connect(ws)
        try:
            while True:  # the dashboard only listens; this keeps the connection open
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await manager.disconnect(ws)

    # ------------------------------------------------------------------ pages
    @app.get("/", include_in_schema=False)
    async def dashboard():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/benchmark", include_in_schema=False)
    async def benchmark_page():
        return FileResponse(STATIC_DIR / "benchmark.html")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon():
        return Response(status_code=204)

    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = create_app()
