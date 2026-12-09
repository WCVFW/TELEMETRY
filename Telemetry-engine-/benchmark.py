"""API performance benchmark: raw data vs LTTB-downsampled data.

    python benchmark.py                          # server at http://127.0.0.1:8000
    python benchmark.py --url http://127.0.0.1:8001 --repeats 20

The server must be running and must hold enough history (for the 24-hour row, create it with
`python simulator.py --backfill 24 --no-live`). For every time range the four metric histories
are requested the way the dashboard requests them, first raw and then with LTTB, and the script
records points sent, payload size and response time. Results are printed and saved to
results/benchmark_api.md and results/benchmark_api.json.

Chart FPS can only be measured in a browser: open http://127.0.0.1:8000/benchmark for that part.
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
import urllib.parse
import urllib.request
from pathlib import Path

METRICS = ("cpu", "memory", "latency", "errors")
RANGES = (("Last 5 minutes", 300), ("Last 1 hour", 3600), ("Last 24 hours", 86400))
RESULTS = Path(__file__).resolve().parent / "results"


def get(url: str) -> tuple[bytes, float]:
    t0 = time.perf_counter()
    with urllib.request.urlopen(url, timeout=120) as r:
        body = r.read()
    return body, (time.perf_counter() - t0) * 1000


def measure(base: str, start: float, end: float, params: dict, repeats: int) -> dict:
    """Request all four metrics `repeats` times; report the median of the per-request totals."""
    totals, server, size, points, stored = [], [], 0, 0, 0
    for _ in range(repeats):
        t_sum = s_sum = 0.0
        size = points = stored = 0
        for m in METRICS:
            q = urllib.parse.urlencode({"metric": m, "start": f"{start:.3f}", "end": f"{end:.3f}", **params})
            body, ms = get(f"{base}/history?{q}")
            data = json.loads(body)
            t_sum += ms
            s_sum += data["query_ms"]
            size += len(body)
            points += data["returned_count"]
            stored += data["raw_count"]
        totals.append(t_sum)
        server.append(s_sum)
    return {"points": points, "stored": stored, "bytes": size,
            "response_ms": statistics.median(totals), "server_ms": statistics.median(server)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--repeats", type=int, default=10)
    p.add_argument("--max-points", type=int, default=500)
    args = p.parse_args()
    base = args.url.rstrip("/")

    stats = json.loads(get(f"{base}/stats")[0])
    if not stats["metrics"]:
        raise SystemExit("No data stored. Run: python simulator.py --backfill 24 --no-live")
    last = max(m["last_ts"] for m in stats["metrics"].values())
    first = min(m["first_ts"] for m in stats["metrics"].values())
    end = last + 1
    print(f"Server {base}: {stats['total_readings']:,} readings stored, covering {(last - first) / 3600:.1f} h\n")

    modes = (("Raw", {"downsample": "false"}),
             (f"LTTB ({args.max_points} / chart)", {"downsample": "true", "max_points": str(args.max_points)}))
    rows = []
    for label, seconds in RANGES:
        if last - first < seconds * 0.9:
            print(f"  skipping {label}: not enough history stored")
            continue
        for mode, params in modes:
            r = measure(base, end - seconds, end, params, args.repeats)
            r.update(range=label, mode=mode)
            rows.append(r)
            print(f"  {label:<15} {mode:<18} {r['points']:>8,} pts  {r['bytes'] / 1024:>9.1f} KB  "
                  f"{r['response_ms']:>8.1f} ms (server {r['server_ms']:.1f} ms)")

    header = ("| Time range | Data | Points sent (4 charts) | Payload size | Response time (ms) | Server time (ms) |\n"
              "|---|---|---|---|---|---|")
    lines = []
    for r in rows:
        size = f"{r['bytes'] / 1024:.1f} KB" if r["bytes"] < 1024 * 1024 else f"{r['bytes'] / 1024 / 1024:.2f} MB"
        lines.append(f"| {r['range']} | {r['mode']} | {r['points']:,} of {r['stored']:,} | {size} | "
                     f"{r['response_ms']:.1f} | {r['server_ms']:.1f} |")
    table = header + "\n" + "\n".join(lines)

    reductions = []
    for label, _ in RANGES:
        pair = [r for r in rows if r["range"] == label]
        if len(pair) == 2 and pair[1]["bytes"]:
            raw, small = pair
            reductions.append(f"- {label}: payload {raw['bytes'] / small['bytes']:.0f}x smaller, "
                              f"response {raw['response_ms'] / small['response_ms']:.1f}x faster")

    env = (f"Python {platform.python_version()} on {platform.system()} {platform.release()}, "
           f"{args.repeats} repeats per row (median), requests sent one after another to {base}.")
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "benchmark_api.md").write_text(
        f"# API benchmark: raw vs LTTB\n\n{table}\n\n" + "\n".join(reductions) + f"\n\n{env}\n\n"
        "Generated by `python benchmark.py`. Chart FPS is measured in the browser at `/benchmark`.\n",
        encoding="utf-8")
    (RESULTS / "benchmark_api.json").write_text(json.dumps({"env": env, "rows": rows}, indent=2), encoding="utf-8")
    print("\n" + table + "\n\n" + "\n".join(reductions))
    print(f"\nSaved to {RESULTS / 'benchmark_api.md'}")


if __name__ == "__main__":
    main()
