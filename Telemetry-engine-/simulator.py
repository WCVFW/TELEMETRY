"""Telemetry simulator: behaves like a real server and reports 4 metrics every interval.

Examples
    python simulator.py                          # 1 reading per metric per second
    python simulator.py --interval 0.5           # change the sending rate (2 per second)
    python simulator.py --spike-every 45         # inject a random spike every ~45 s
    python simulator.py --backfill 24            # first create 24 hours of past data, then go live
    python simulator.py --backfill 24 --no-live  # only create past data, then exit

While it runs: press ENTER to inject a spike on a random metric, or type a metric name
(cpu / memory / latency / errors) and press ENTER to spike that metric.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import threading
import time
import urllib.error
import urllib.request

METRICS = ("cpu", "memory", "latency", "errors")

# Values used while a spike is active (normal: cpu ~35 %, memory ~55 %, latency ~80 ms, errors ~0-1).
SPIKE_VALUES = {"cpu": 96.0, "memory": 93.0, "latency": 900.0, "errors": 25.0}


class TelemetryModel:
    """Produces realistic-looking metrics: daily/minute waves, slow drift and random noise."""

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.memory = 55.0
        self.spike_metric: str | None = None
        self.spike_left = 0

    def start_spike(self, metric: str | None = None, length: int = 3) -> str:
        self.spike_metric = metric or self.rng.choice(METRICS)
        self.spike_left = length
        return self.spike_metric

    def sample(self, t: float) -> dict[str, float]:
        g = self.rng.gauss
        hour_wave = math.sin(2 * math.pi * t / 3600)        # load rises and falls during the hour
        short_wave = math.sin(2 * math.pi * t / 900)        # smaller 15-minute cycle

        cpu = 35 + 8 * hour_wave + 3 * short_wave + g(0, 2)
        self.memory = min(72, max(45, self.memory + g(0, 0.03)))  # slow random drift
        memory = self.memory + g(0, 0.3)
        latency = self.rng.lognormvariate(math.log(80 + 0.6 * (cpu - 35)), 0.08)
        errors = float(sum(self.rng.random() < 0.04 for _ in range(10)))

        values = {"cpu": cpu, "memory": memory, "latency": latency, "errors": errors}
        if self.spike_left > 0 and self.spike_metric:
            values[self.spike_metric] = SPIKE_VALUES[self.spike_metric] * (1 + g(0, 0.03))
            self.spike_left -= 1
        values["cpu"] = min(100.0, max(0.0, values["cpu"]))
        values["memory"] = min(100.0, max(0.0, values["memory"]))
        return {k: round(v, 2) for k, v in values.items()}


def post(url: str, payload, broadcast: bool = True, timeout: float = 30) -> dict:
    full = url if broadcast else f"{url}?broadcast=false"
    body = json.dumps(payload).encode()
    req = urllib.request.Request(full, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def backfill(url: str, hours: float, interval: float, model: TelemetryModel, batch: int = 20_000) -> None:
    """Create `hours` of past data quickly (with a spike roughly every 10 minutes)."""
    steps = int(hours * 3600 / interval)
    start = time.time() - steps * interval
    print(f"Backfilling {hours:g} h of history ({steps * len(METRICS):,} readings)...")
    buffer: list[dict] = []
    sent = anomalies = 0
    began = time.time()
    for i in range(steps):
        ts = start + i * interval
        if model.rng.random() < interval / 600:  # about one spike per 10 minutes
            model.start_spike()
        for metric, value in model.sample(ts - start).items():
            buffer.append({"metric": metric, "value": value, "timestamp": round(ts, 3)})
        if len(buffer) >= batch or i == steps - 1:
            result = post(url, buffer, broadcast=False, timeout=120)
            sent += result["accepted"]
            anomalies += result["anomalies"]
            buffer.clear()
            print(f"\r  {sent:,} readings stored, {anomalies:,} anomalies", end="", flush=True)
    print(f"\nBackfill done in {time.time() - began:.1f} s.")


def listen_for_keyboard(model: TelemetryModel, length: int) -> None:
    for line in sys.stdin:
        name = line.strip().lower()
        metric = model.start_spike(name if name in METRICS else None, length)
        print(f"  >> spike injected on {metric}")


def continue_from_last(url: str, model: TelemetryModel) -> None:
    """Start memory at its last stored value, so a restart does not look like a sudden jump."""
    latest_url = url.rsplit("/metrics", 1)[0] + "/latest?metric=memory&limit=1"
    try:
        with urllib.request.urlopen(latest_url, timeout=5) as resp:
            rows = json.loads(resp.read())
        if rows:
            model.memory = min(72.0, max(45.0, float(rows[0]["value"])))
    except (urllib.error.URLError, OSError, ValueError, KeyError):
        pass  # no history yet: keep the default


def run_live(url: str, interval: float, model: TelemetryModel, spike_every: float, spike_len: int) -> None:
    continue_from_last(url, model)
    threading.Thread(target=listen_for_keyboard, args=(model, spike_len), daemon=True).start()
    print(f"Streaming to {url} every {interval:g} s.  ENTER = spike, Ctrl+C = stop.")
    began = time.time()
    next_tick = began
    next_auto_spike = began + spike_every if spike_every > 0 else float("inf")
    while True:
        now = time.time()
        if now >= next_auto_spike:
            print(f"  >> automatic spike on {model.start_spike(length=spike_len)}")
            next_auto_spike = now + spike_every * random.uniform(0.7, 1.3)
        values = model.sample(now - began)
        payload = [{"metric": m, "value": v, "timestamp": round(now, 3)} for m, v in values.items()]
        try:
            result = post(url, payload)
            flags = {r["metric"] for r in result["readings"] if r["anomaly"]}
            line = "  ".join(f"{m}={v:<7}" + ("!" if m in flags else " ") for m, v in values.items())
            print(f"{time.strftime('%H:%M:%S')}  {line}")
        except (urllib.error.URLError, OSError) as e:
            print(f"{time.strftime('%H:%M:%S')}  backend not reachable: {e}")
        next_tick += interval
        time.sleep(max(0.0, next_tick - time.time()))


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Telemetry simulator", formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://127.0.0.1:8000/metrics", help="backend /metrics URL")
    p.add_argument("--interval", type=float, default=1.0, help="seconds between readings (default 1)")
    p.add_argument("--spike-every", type=float, default=0, help="inject a random spike about every N seconds (0 = off)")
    p.add_argument("--spike-len", type=int, default=3, help="how many readings a spike lasts (default 3)")
    p.add_argument("--backfill", type=float, default=0, help="first create this many hours of past data")
    p.add_argument("--no-live", action="store_true", help="exit after the backfill")
    p.add_argument("--seed", type=int, default=None, help="random seed (same seed = same data)")
    args = p.parse_args(argv)

    if args.interval <= 0:
        p.error("--interval must be greater than 0")
    model = TelemetryModel(args.seed)
    try:
        if args.backfill > 0:
            backfill(args.url, args.backfill, args.interval, model)
        if not args.no_live:
            run_live(args.url, args.interval, model, args.spike_every, args.spike_len)
    except KeyboardInterrupt:
        print("\nSimulator stopped.")
    except urllib.error.URLError as e:
        sys.exit(f"Cannot reach the backend at {args.url}: {e}")


if __name__ == "__main__":
    main()
