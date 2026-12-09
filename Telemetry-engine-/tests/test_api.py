import time

import numpy as np


def normal_batch(metric, start, n, mean, sd, seed=0):
    rng = np.random.default_rng(seed)
    return [{"metric": metric, "value": float(mean + rng.normal(0, sd)), "timestamp": start + i} for i in range(n)]


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["stored_readings"] == 0


def test_ingest_single_reading(client):
    r = client.post("/metrics", json={"metric": "cpu", "value": 42.5})
    assert r.status_code == 200
    body = r.json()
    assert body["accepted"] == 1
    assert body["readings"][0]["metric"] == "cpu"
    assert client.get("/health").json()["stored_readings"] == 1


def test_ingest_batch_and_detect_spike(client):
    t0 = time.time() - 200
    batch = normal_batch("latency", t0, 100, 80, 3)
    batch.append({"metric": "latency", "value": 900.0, "timestamp": t0 + 150})
    r = client.post("/metrics", json=batch)
    assert r.status_code == 200
    assert r.json()["accepted"] == 101
    assert r.json()["anomalies"] == 1
    recent = client.get("/anomalies/recent").json()
    assert recent[0]["value"] == 900.0 and recent[0]["metric"] == "latency"


def test_rejects_unknown_metric(client):
    assert client.post("/metrics", json={"metric": "disk", "value": 1}).status_code == 422
    assert client.get("/history", params={"metric": "disk"}).status_code == 400


def test_rejects_empty_batch(client):
    assert client.post("/metrics", json=[]).status_code == 400


def test_history_raw_and_downsampled(client):
    t0 = time.time() - 5_000
    client.post("/metrics", json=normal_batch("cpu", t0, 3_000, 35, 2), params={"broadcast": "false"})
    params = {"metric": "cpu", "start": t0 - 1, "end": t0 + 4_000}

    raw = client.get("/history", params={**params, "downsample": "false"}).json()
    assert raw["raw_count"] == 3_000 and raw["returned_count"] == 3_000 and not raw["downsampled"]

    small = client.get("/history", params={**params, "max_points": 300}).json()
    assert small["raw_count"] == 3_000 and small["returned_count"] == 300 and small["downsampled"]
    ts = [p[0] for p in small["points"]]
    assert ts == sorted(ts)


def test_history_keeps_all_anomalies_when_downsampled(client):
    t0 = time.time() - 5_000
    batch = normal_batch("memory", t0, 3_000, 55, 0.3)
    for i in (500, 1_500, 2_500):
        batch[i]["value"] = 95.0
    client.post("/metrics", json=batch, params={"broadcast": "false"})
    h = client.get("/history", params={"metric": "memory", "start": t0 - 1, "end": t0 + 4_000, "max_points": 50}).json()
    assert h["returned_count"] == 50
    assert len(h["anomalies"]) == 3


def test_history_time_filter(client):
    t0 = 1_000_000.0
    client.post("/metrics", json=normal_batch("errors", t0, 100, 0, 0.1))
    h = client.get("/history", params={"metric": "errors", "start": t0 + 10, "end": t0 + 19}).json()
    assert h["raw_count"] == 10


def test_history_bad_range(client):
    assert client.get("/history", params={"metric": "cpu", "start": 10, "end": 5}).status_code == 400


def test_latest_and_stats(client):
    t0 = time.time() - 10
    client.post("/metrics", json=[{"metric": "cpu", "value": float(v), "timestamp": t0 + v} for v in range(5)])
    latest = client.get("/latest", params={"metric": "cpu", "limit": 2}).json()
    assert [r["value"] for r in latest] == [4.0, 3.0]
    stats = client.get("/stats").json()
    assert stats["total_readings"] == 5
    assert stats["metrics"]["cpu"]["last_value"] == 4.0


def test_config(client):
    cfg = client.get("/config").json()
    assert [m["key"] for m in cfg["metrics"]] == ["cpu", "memory", "latency", "errors"]
    assert cfg["zscore"]["threshold"] == 4.0


def test_websocket_receives_new_readings(client):
    with client.websocket_connect("/ws") as ws:
        client.post("/metrics", json={"metric": "memory", "value": 55.0})
        msg = ws.receive_json()
    assert msg["type"] == "readings"
    assert msg["data"][0]["metric"] == "memory" and msg["data"][0]["value"] == 55.0


def test_dashboard_pages_served(client):
    assert "Telemetry Analytics Engine" in client.get("/").text
    assert client.get("/benchmark").status_code == 200
    assert client.get("/static/vendor/echarts.min.js").status_code == 200
