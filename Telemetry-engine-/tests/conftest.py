import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture
def client(tmp_path):
    """A fresh app with its own temporary database for every test."""
    settings = Settings(db_path=str(tmp_path / "test.duckdb"), zscore_window=30, zscore_threshold=4.0,
                        zscore_min_samples=10)
    with TestClient(create_app(settings)) as c:
        yield c
