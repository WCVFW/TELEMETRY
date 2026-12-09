from app.storage import Store


def test_insert_and_query_in_time_order():
    s = Store(":memory:")
    s.insert_many([(3.0, "cpu", 30.0, 0.0, False), (1.0, "cpu", 10.0, 0.0, False), (2.0, "cpu", 20.0, 0.0, False)])
    ts, values = s.history("cpu", 0, 10)
    assert ts.tolist() == [1.0, 2.0, 3.0]
    assert values.tolist() == [10.0, 20.0, 30.0]


def test_metrics_are_separate():
    s = Store(":memory:")
    s.insert_many([(1.0, "cpu", 1.0, 0.0, False), (1.0, "memory", 2.0, 0.0, False)])
    assert s.history("memory", 0, 10)[1].tolist() == [2.0]


def test_anomalies_and_summary():
    s = Store(":memory:")
    s.insert_many([(1.0, "latency", 80.0, 0.1, False), (2.0, "latency", 900.0, 40.0, True)])
    assert s.anomalies("latency", 0, 10, 100) == [(2.0, 900.0, 40.0)]
    summary = s.summary()["latency"]
    assert summary["count"] == 2 and summary["anomalies"] == 1 and summary["last_value"] == 900.0


def test_persists_to_file(tmp_path):
    path = tmp_path / "db" / "t.duckdb"
    s = Store(path)
    s.insert_many([(1.0, "cpu", 5.0, 0.0, False)])
    s.close()
    assert Store(path).count() == 1
