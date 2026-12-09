import numpy as np
import pytest

from app.lttb import lttb, lttb_indices


def test_returns_everything_when_threshold_is_large():
    x = np.arange(10.0)
    y = np.sin(x)
    assert lttb_indices(x, y, 10).tolist() == list(range(10))
    assert lttb_indices(x, y, 50).tolist() == list(range(10))


def test_returns_everything_when_threshold_too_small():
    x = np.arange(10.0)
    assert lttb_indices(x, x, 2).tolist() == list(range(10))


def test_output_size_and_endpoints():
    x = np.arange(10_000.0)
    y = np.random.default_rng(0).normal(size=x.size)
    idx = lttb_indices(x, y, 500)
    assert idx.size == 500
    assert idx[0] == 0 and idx[-1] == x.size - 1


def test_indices_sorted_and_unique():
    x = np.arange(5_000.0)
    y = np.random.default_rng(1).normal(size=x.size)
    idx = lttb_indices(x, y, 300)
    assert np.all(np.diff(idx) > 0)


def test_keeps_a_single_spike():
    """The whole point of LTTB: a one-point spike survives heavy downsampling."""
    x = np.arange(86_400.0)
    y = np.full(x.size, 50.0) + np.random.default_rng(2).normal(0, 1, x.size)
    y[40_000] = 900.0
    rx, ry = lttb(x, y, 500)
    assert 40_000.0 in rx
    assert ry.max() == 900.0


def test_keeps_minimum_as_well():
    x = np.arange(20_000.0)
    y = np.zeros(x.size)
    y[12_345] = -100.0
    _, ry = lttb(x, y, 200)
    assert ry.min() == -100.0


def test_unequal_lengths_rejected():
    with pytest.raises(ValueError):
        lttb_indices(np.arange(5.0), np.arange(4.0), 3)
