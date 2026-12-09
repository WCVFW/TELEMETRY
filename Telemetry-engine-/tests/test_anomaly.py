import numpy as np
import pytest

from app.anomaly import RollingZScore


def feed(det, metric, values):
    return [det.score(metric, v) for v in values]


def test_no_decision_during_warm_up():
    det = RollingZScore(window=60, threshold=3, min_samples=20)
    scores = feed(det, "cpu", [50.0] * 19 + [500.0])
    assert not any(s.anomaly for s in scores)


def test_detects_a_spike():
    det = RollingZScore(window=60, threshold=3, min_samples=20)
    rng = np.random.default_rng(0)
    feed(det, "latency", 80 + rng.normal(0, 3, 60))
    s = det.score("latency", 900.0)
    assert s.anomaly and s.zscore > 10


def test_normal_values_not_flagged():
    det = RollingZScore(window=60, threshold=4, min_samples=20)
    rng = np.random.default_rng(1)
    scores = feed(det, "cpu", 35 + rng.normal(0, 2, 5_000))
    false_alarm_rate = sum(s.anomaly for s in scores) / len(scores)
    assert false_alarm_rate < 0.005  # under 0.5 % of normal readings


def test_low_values_flagged_too():
    det = RollingZScore(window=30, threshold=3, min_samples=10)
    feed(det, "memory", 60 + np.random.default_rng(2).normal(0, 0.5, 30))
    s = det.score("memory", 40.0)
    assert s.anomaly and s.zscore < 0


def test_metrics_have_separate_windows():
    det = RollingZScore(window=30, threshold=3, min_samples=10)
    feed(det, "cpu", [30.0 + (i % 3) for i in range(30)])
    assert det.window_size("cpu") == 30
    assert det.window_size("memory") == 0
    assert not det.score("memory", 90.0).anomaly  # memory has no history yet


def test_flat_window_does_not_divide_by_zero():
    det = RollingZScore(window=20, threshold=3, min_samples=5)
    feed(det, "errors", [0.0] * 20)
    assert det.score("errors", 0.0).zscore == 0.0
    assert det.score("errors", 5.0).anomaly


def test_noise_floor_ignores_tiny_changes():
    det = RollingZScore(window=20, threshold=3, min_samples=5, min_std={"errors": 1.0})
    feed(det, "errors", [0.0] * 20)
    assert not det.score("errors", 1.0).anomaly      # 1 error after a quiet minute is normal
    assert det.score("errors", 25.0).anomaly          # 25 errors is not


def test_window_adapts_to_a_new_level():
    det = RollingZScore(window=30, threshold=3, min_samples=10)
    rng = np.random.default_rng(3)
    feed(det, "memory", 50 + rng.normal(0, 0.5, 30))
    feed(det, "memory", 70 + rng.normal(0, 0.5, 40))  # level moved and stayed there
    assert not det.score("memory", 70.2).anomaly


def test_second_spike_soon_after_first_is_detected():
    """A spike must not hide the next one while it is still inside the window."""
    det = RollingZScore(window=60, threshold=4, min_samples=20)
    rng = np.random.default_rng(4)
    feed(det, "latency", 80 + rng.normal(0, 3, 60))
    first = feed(det, "latency", [900.0, 910.0, 890.0])
    feed(det, "latency", 80 + rng.normal(0, 3, 20))      # only 20 s later, spike still in window
    second = feed(det, "latency", [900.0, 905.0, 895.0])
    assert all(s.anomaly for s in first)
    assert all(s.anomaly for s in second)


def test_level_shift_adopted_within_a_minute():
    det = RollingZScore(window=60, threshold=4, min_samples=20)
    rng = np.random.default_rng(5)
    feed(det, "memory", 50 + rng.normal(0, 0.5, 60))
    flags = [s.anomaly for s in feed(det, "memory", 70 + rng.normal(0, 0.5, 120))]
    assert not any(flags[60:])                           # normal again well within a minute


def test_warm_up_fills_window():
    det = RollingZScore(window=10, threshold=3, min_samples=5)
    det.warm_up("cpu", range(100))
    assert det.window_size("cpu") == 10


@pytest.mark.parametrize("kwargs", [{"window": 1}, {"window": 10, "min_samples": 1}, {"window": 10, "min_samples": 11}])
def test_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        RollingZScore(**kwargs)
