"""Request and response models (validated automatically by FastAPI / Pydantic)."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field, field_validator

from .config import METRICS


class ReadingIn(BaseModel):
    """One reading sent by the simulator (or any other agent)."""

    metric: str = Field(..., examples=["cpu"], description=f"One of: {', '.join(METRICS)}")
    value: float = Field(..., examples=[42.5])
    timestamp: Optional[float] = Field(
        None, description="Unix time in seconds. If missing, the server time is used.", examples=[1765280000.0]
    )

    @field_validator("metric")
    @classmethod
    def known_metric(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in METRICS:
            raise ValueError(f"metric must be one of {list(METRICS)}")
        return v


class ReadingOut(BaseModel):
    ts: float
    metric: str
    value: float
    zscore: float
    anomaly: bool


class IngestResult(BaseModel):
    accepted: int
    anomalies: int
    readings: list[ReadingOut]


class HistoryOut(BaseModel):
    metric: str
    start: float
    end: float
    raw_count: int = Field(..., description="Points stored in the database for this range")
    returned_count: int = Field(..., description="Points sent in this response")
    downsampled: bool
    query_ms: float = Field(..., description="Time spent on the server (database + LTTB)")
    points: list[list[float]] = Field(..., description="[timestamp, value] pairs, ordered by time")
    anomalies: list[list[float]] = Field(
        ..., description="[timestamp, value, zscore] of every anomaly in the range (never downsampled)"
    )
