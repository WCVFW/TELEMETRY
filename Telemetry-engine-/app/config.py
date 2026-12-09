"""Application settings.

Every value can be changed with an environment variable, for example:

    set TELEMETRY_ZSCORE_THRESHOLD=2.5      (Windows)
    export TELEMETRY_ZSCORE_THRESHOLD=2.5   (Linux / macOS)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Metric name -> (display label, unit). The order here is the order on the dashboard.
METRICS: dict[str, tuple[str, str]] = {
    "cpu": ("CPU Usage", "%"),
    "memory": ("Memory Usage", "%"),
    "latency": ("Request Latency", "ms"),
    "errors": ("Error Count", "errors/s"),
}


# Noise floor for the standard deviation of each metric. Without it, a very quiet window
# (for example errors = 0, 0, 1, 0 ...) makes tiny normal changes look like huge z-scores.
MIN_STD: dict[str, float] = {"cpu": 1.0, "memory": 0.5, "latency": 5.0, "errors": 1.0}


def _env(name: str, default, cast=str):
    value = os.getenv(f"TELEMETRY_{name}")
    return default if value is None else cast(value)


@dataclass(frozen=True)
class Settings:
    # Storage
    db_path: str = field(default_factory=lambda: _env("DB_PATH", str(BASE_DIR / "data" / "telemetry.duckdb")))

    # Rolling Z-Score anomaly detection
    zscore_window: int = field(default_factory=lambda: _env("ZSCORE_WINDOW", 60, int))
    zscore_threshold: float = field(default_factory=lambda: _env("ZSCORE_THRESHOLD", 4.0, float))
    zscore_min_samples: int = field(default_factory=lambda: _env("ZSCORE_MIN_SAMPLES", 20, int))

    # LTTB downsampling
    default_max_points: int = field(default_factory=lambda: _env("MAX_POINTS", 500, int))

    # Safety limits for the API
    max_batch_size: int = field(default_factory=lambda: _env("MAX_BATCH", 50_000, int))
    max_anomalies_returned: int = field(default_factory=lambda: _env("MAX_ANOMALIES", 2_000, int))


def get_settings() -> Settings:
    return Settings()
