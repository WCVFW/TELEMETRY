"""Rolling Z-Score anomaly detection.

For every new value x of a metric we look at the last N values of that metric
(the moving window) and compute

    z = (x - mean) / std

If |z| > threshold the value is an anomaly. The value is then added to the window,
so the "normal" level adapts when a metric slowly changes over time.

An anomalous value is added to the window *clipped* to mean +/- threshold * std. Without
this, one 900 ms spike stays in the window for a whole minute, inflates the standard
deviation and hides the next spike. With clipping, a short spike cannot hide the next one,
while a real lasting change of level is still adopted after a few readings
(see results/detector_evaluation.md).

`min_std` is a per-metric noise floor for the standard deviation: when a window is very
quiet (for example the error count is 0 for a whole minute) a normal small change would
otherwise produce a huge z-score.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

import numpy as np

# Smallest standard deviation used, so a perfectly flat window does not divide by zero.
_MIN_STD = 1e-9


@dataclass(frozen=True)
class Score:
    zscore: float
    anomaly: bool


class RollingZScore:
    """Keeps one moving window per metric. Thread-safe."""

    def __init__(self, window: int = 60, threshold: float = 3.0, min_samples: int = 20,
                 min_std: dict[str, float] | None = None):
        if window < 2:
            raise ValueError("window must be at least 2")
        if min_samples < 2 or min_samples > window:
            raise ValueError("min_samples must be between 2 and window")
        self.window = window
        self.threshold = threshold
        self.min_samples = min_samples
        self.min_std = dict(min_std or {})
        self._windows: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _window_for(self, metric: str) -> deque[float]:
        win = self._windows.get(metric)
        if win is None:
            win = self._windows[metric] = deque(maxlen=self.window)
        return win

    def score(self, metric: str, value: float) -> Score:
        """Score one value against the current window, then add it to the window."""
        with self._lock:
            win = self._window_for(metric)
            if len(win) < self.min_samples:
                result = Score(0.0, False)  # not enough history yet to judge
            else:
                arr = np.fromiter(win, dtype=np.float64, count=len(win))
                mean = arr.mean()
                std = max(arr.std(), self.min_std.get(metric, 0.0))
                if std < _MIN_STD:
                    z = 0.0 if abs(value - mean) < _MIN_STD else float(np.sign(value - mean)) * 1e6
                else:
                    z = (value - mean) / std
                result = Score(float(z), abs(z) > self.threshold)
                if result.anomaly:
                    # Clip before storing, so the spike does not inflate the window (see module doc).
                    win.append(float(mean + np.sign(value - mean) * self.threshold * std))
                    return result
            win.append(float(value))
            return result

    def warm_up(self, metric: str, values) -> None:
        """Fill a window with past values (used at start-up so detection works immediately)."""
        with self._lock:
            win = self._window_for(metric)
            win.clear()
            win.extend(float(v) for v in list(values)[-self.window:])

    def window_size(self, metric: str) -> int:
        with self._lock:
            return len(self._windows.get(metric, ()))
