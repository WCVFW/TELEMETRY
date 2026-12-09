"""Largest-Triangle-Three-Buckets (LTTB) downsampling.

Reference: S. Steinarsson, "Downsampling Time Series for Visual Representation",
M.Sc. thesis, University of Iceland, 2013.

Idea: keep the first and last point, split the rest into equal buckets and, from each
bucket, keep the one point that forms the largest triangle with the point kept from the
previous bucket and the average of the next bucket. Points far from the straight line
between their neighbours (peaks and dips) make large triangles, so the shape of the
chart survives even when most points are dropped. Runs in O(n).
"""
from __future__ import annotations

import numpy as np

# Below this many points per bucket a plain Python loop beats NumPy (less overhead per call).
SMALL_BUCKET = 48


def lttb_indices(x: np.ndarray, y: np.ndarray, threshold: int) -> np.ndarray:
    """Return the indices of the points to keep (sorted, always including first and last).

    x must be sorted ascending. If threshold >= len(x) or threshold < 3, every index is returned.
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    n = x.shape[0]
    if x.shape != y.shape:
        raise ValueError("x and y must have the same length")
    if threshold >= n or threshold < 3:
        return np.arange(n)

    buckets = threshold - 2
    every = (n - 2) / buckets  # bucket size (the first and last point are buckets of their own)

    # Bucket boundaries [starts[i], ends[i]) and the average point of every bucket, computed
    # in one vectorised step. Bucket i is compared with the average of bucket i + 1.
    edges = (np.floor(np.arange(buckets + 1) * every) + 1).astype(np.int64)
    starts, ends = edges[:-1], edges[1:]
    counts = ends - starts
    avg_x = np.add.reduceat(x[: n - 1], starts) / counts
    avg_y = np.add.reduceat(y[: n - 1], starts) / counts
    next_x = np.append(avg_x[1:], x[n - 1]).tolist()  # the last bucket looks at the final point
    next_y = np.append(avg_y[1:], y[n - 1]).tolist()
    starts_l, ends_l = starts.tolist(), ends.tolist()

    selected = np.empty(threshold, dtype=np.int64)
    selected[0] = 0
    selected[-1] = n - 1
    a = 0  # index of the point selected in the previous bucket

    if every < SMALL_BUCKET:
        # Small buckets: plain Python is faster than starting NumPy for a handful of points.
        xl, yl = x.tolist(), y.tolist()
        for i in range(buckets):
            ax, ay = xl[a], yl[a]
            cx, cy = next_x[i], next_y[i]
            dx, dy = ax - cx, cy - ay
            best, best_area = starts_l[i], -1.0
            for j in range(starts_l[i], ends_l[i]):
                area = abs(dx * (yl[j] - ay) - (ax - xl[j]) * dy)
                if area > best_area:
                    best, best_area = j, area
            a = best
            selected[i + 1] = a
    else:
        for i in range(buckets):
            s, e = starts_l[i], ends_l[i]
            ax, ay = x[a], y[a]
            cx, cy = next_x[i], next_y[i]
            # Twice the area of triangle (A, candidate, C) for every candidate in the bucket.
            area = np.abs((ax - cx) * (y[s:e] - ay) - (ax - x[s:e]) * (cy - ay))
            a = s + int(area.argmax())
            selected[i + 1] = a

    return selected


def lttb(x: np.ndarray, y: np.ndarray, threshold: int) -> tuple[np.ndarray, np.ndarray]:
    """Downsample (x, y) to at most `threshold` points. Returns the reduced (x, y)."""
    idx = lttb_indices(x, y, threshold)
    return np.asarray(x)[idx], np.asarray(y)[idx]
