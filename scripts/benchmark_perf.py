"""
Local Performance & Bundle Benchmark for KI.AI.
Measures actual local API latency, database query latency, static payload sizes,
CV frame latency, and process memory usage.
"""

import json
import os
import sys
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from scripts.benchmark_cv import run_benchmark
from web_app import app, db


def measure_bundle_sizes():
    files = [
        "templates/index.html",
        "static/css/style.css",
        "static/css/production.css",
        "static/js/production_app.js",
        "templates/admin.html",
        "static/js/admin_production.js",
    ]
    sizes = {}
    total = 0
    for f in files:
        p = Path(f)
        kb = round(p.stat().st_size / 1024.0, 2) if p.is_file() else 0.0
        sizes[f] = kb
        total += kb
    sizes["total_kb"] = round(total, 2)
    return sizes


def measure_api_and_db_latency():
    app.config["TESTING"] = True
    timings = {}
    with app.test_client() as c:
        for route in ["/", "/healthz", "/api/poses", "/api/surya", "/api/teachers", "/api/kiki/status"]:
            runs = []
            for _ in range(5):
                t0 = time.perf_counter()
                resp = c.get(route)
                runs.append((time.perf_counter() - t0) * 1000.0)
            timings[route] = {
                "status": resp.status_code,
                "avg_ms": round(sum(runs) / len(runs), 2),
                "max_ms": round(max(runs), 2),
            }

    db_runs = []
    for _ in range(10):
        t0 = time.perf_counter()
        db.get_all_poses()
        db_runs.append((time.perf_counter() - t0) * 1000.0)
    db_ms = round(sum(db_runs) / len(db_runs), 2)
    return timings, db_ms


if __name__ == "__main__":
    tracemalloc.start()
    bundles = measure_bundle_sizes()
    api_timings, db_avg_ms = measure_api_and_db_latency()
    cv_rep = run_benchmark()
    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    report = {
        "bundle_sizes_kb": bundles,
        "api_latencies_ms": api_timings,
        "db_get_all_poses_avg_ms": db_avg_ms,
        "cv_benchmark": {k: v for k, v in cv_rep.items() if k != "samples"},
        "python_traced_memory_mb": {
            "current_mb": round(current_mem / (1024 * 1024), 2),
            "peak_mb": round(peak_mem / (1024 * 1024), 2),
        },
    }
    Path("docs/perf_metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
