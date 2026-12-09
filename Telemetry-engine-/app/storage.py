"""Storage module: every reading is saved in DuckDB.

DuckDB is an embedded analytical database: it runs inside the Python process (no server
to install) and is very fast for the time-range scans a monitoring dashboard needs.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Iterable, Sequence

import duckdb
import numpy as np
import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS metrics (
    ts      DOUBLE  NOT NULL,   -- Unix time in seconds
    metric  VARCHAR NOT NULL,   -- cpu / memory / latency / errors
    value   DOUBLE  NOT NULL,
    zscore  DOUBLE  NOT NULL,   -- rolling Z-score at the time it arrived
    anomaly BOOLEAN NOT NULL
)
"""

Row = tuple[float, str, float, float, bool]  # (ts, metric, value, zscore, anomaly)


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        self._con = duckdb.connect(self.path)
        self._write_lock = threading.Lock()  # one writer at a time
        with self._cursor() as cur:
            cur.execute(SCHEMA)

    def _cursor(self) -> duckdb.DuckDBPyConnection:
        """A fresh cursor per operation: DuckDB's recommended way to use one database from many threads."""
        return self._con.cursor()

    def close(self) -> None:
        self._con.close()

    # ---------- write ----------
    def insert_many(self, rows: Sequence[Row]) -> None:
        if not rows:
            return
        frame = pd.DataFrame.from_records(rows, columns=["ts", "metric", "value", "zscore", "anomaly"])
        with self._write_lock, self._cursor() as cur:
            cur.register("incoming", frame)
            cur.execute("INSERT INTO metrics SELECT ts, metric, value, zscore, anomaly FROM incoming")
            cur.unregister("incoming")

    # ---------- read ----------
    def history(self, metric: str, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
        """All (ts, value) of one metric between start and end, ordered by time.

        Readings almost always arrive in time order, so instead of asking DuckDB to sort
        (ORDER BY costs about two thirds of the query time) we check the order in NumPy
        and only sort when needed.
        """
        with self._cursor() as cur:
            res = cur.execute(
                "SELECT ts, value FROM metrics WHERE metric = ? AND ts BETWEEN ? AND ?",
                [metric, start, end],
            ).fetchnumpy()
        ts = np.asarray(res["ts"], dtype=np.float64)
        values = np.asarray(res["value"], dtype=np.float64)
        if ts.size > 1 and np.any(ts[1:] < ts[:-1]):
            order = np.argsort(ts, kind="stable")
            ts, values = ts[order], values[order]
        return ts, values

    def anomalies(self, metric: str, start: float, end: float, limit: int) -> list[tuple[float, float, float]]:
        with self._cursor() as cur:
            return cur.execute(
                "SELECT ts, value, zscore FROM metrics "
                "WHERE metric = ? AND anomaly AND ts BETWEEN ? AND ? ORDER BY ts LIMIT ?",
                [metric, start, end, limit],
            ).fetchall()

    def recent_anomalies(self, limit: int = 20) -> list[tuple[float, str, float, float]]:
        with self._cursor() as cur:
            return cur.execute(
                "SELECT ts, metric, value, zscore FROM metrics WHERE anomaly ORDER BY ts DESC LIMIT ?",
                [limit],
            ).fetchall()

    def latest(self, metric: str, limit: int = 10) -> list[Row]:
        with self._cursor() as cur:
            return cur.execute(
                "SELECT ts, metric, value, zscore, anomaly FROM metrics WHERE metric = ? ORDER BY ts DESC LIMIT ?",
                [metric, limit],
            ).fetchall()

    def last_values(self, metric: str, n: int) -> list[float]:
        """The last n values of a metric, oldest first (used to warm up the Z-score window)."""
        rows = self.latest(metric, n)
        return [r[2] for r in reversed(rows)]

    def summary(self) -> dict[str, dict]:
        """Per metric: stored count, anomaly count, first/last timestamp and last value."""
        with self._cursor() as cur:
            rows = cur.execute(
                "SELECT metric, COUNT(*), COUNT(*) FILTER (WHERE anomaly), MIN(ts), MAX(ts), arg_max(value, ts) "
                "FROM metrics GROUP BY metric"
            ).fetchall()
        return {
            m: {"count": c, "anomalies": a, "first_ts": f, "last_ts": l, "last_value": v}
            for m, c, a, f, l, v in rows
        }

    def count(self) -> int:
        with self._cursor() as cur:
            return cur.execute("SELECT COUNT(*) FROM metrics").fetchone()[0]

    def clear(self) -> None:
        with self._write_lock, self._cursor() as cur:
            cur.execute("DELETE FROM metrics")


def iter_chunks(items: Sequence, size: int) -> Iterable[Sequence]:
    for i in range(0, len(items), size):
        yield items[i : i + size]
