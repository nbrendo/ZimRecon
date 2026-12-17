"""Measure ingestion, validation, matching and write times. DESTROYS the target database.

    python benchmarks/benchmark.py --url postgresql+psycopg://.../zimrecon_test --events 5000 25000
"""
import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date
from importlib.metadata import version
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class PeakMemory:
    """Peak resident memory of this process and its children (includes the Spark JVM), sampled."""

    def __enter__(self):
        self.peak, self.stop = 0, threading.Event()

        def sample():
            me = psutil.Process()
            while not self.stop.wait(0.1):
                total = 0
                for p in [me, *me.children(recursive=True)]:
                    try:
                        total += p.memory_info().rss
                    except psutil.Error:
                        pass
                self.peak = max(self.peak, total)

        self.thread = threading.Thread(target=sample, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()


def one(url: str, events: int, engine: str) -> dict:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    from zimrecon.cli import ingest_directory
    from zimrecon.db import session_factory
    from zimrecon.generator import generate
    from zimrecon.reconcile import run

    admin = create_engine(url)
    with admin.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    admin.dispose()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    sessions = session_factory(url)
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["ZIMRECON_RAW_DIR"] = str(Path(tmp) / "raw")
        data = Path(tmp) / "data"
        records = generate(data, events=events, days=14)["records"]
        with PeakMemory() as memory:
            ingest, match = {}, {}
            started = time.perf_counter()
            results = ingest_directory(sessions, data, engine=engine, timings=ingest)
            ingest_seconds = time.perf_counter() - started
            summary = run(sessions, date(2026, 12, 31), timings=match)["summary"]
            started = time.perf_counter()
            again = ingest_directory(sessions, data, engine=engine)
            retry_seconds = time.perf_counter() - started
        for path in (Path(tmp) / "raw").glob("*"):
            path.chmod(0o600)  # read-only files cannot be removed on Windows
    return {
        "engine": engine, "events": events, "source_records": records,
        "accepted": sum(r["accepted_rows"] for r in results),
        "ingest_seconds": round(ingest_seconds, 2), "records_per_second": round(records / ingest_seconds),
        "validate_transform_seconds": round(ingest["transform"], 2), "ingest_db_write_seconds": round(ingest["write"], 2),
        "run_load_seconds": round(match["load"], 2), "matching_seconds": round(match["match"], 2),
        "run_db_write_seconds": round(match["write"], 2), "new_matches": summary["new_matches"],
        "retry_seconds": round(retry_seconds, 2),
        "retry_files_detected_as_duplicate": f"{sum(r['duplicate_file'] for r in again)}/{len(again)}",
        "peak_rss_mb": round(memory.peak / 2**20),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="a disposable database whose name ends in _test")
    parser.add_argument("--events", type=int, nargs="+", default=[5000, 25000, 60000])
    parser.add_argument("--engine", choices=["python", "spark"], default="python")
    parser.add_argument("--single", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.url.rsplit("/", 1)[-1].endswith("_test"):
        parser.error("refusing to run: database name must end in _test")
    if args.single:
        print(json.dumps(one(args.url, args.events[0], args.engine)))
        sys.exit()
    results = []
    for size in args.events:  # a fresh process per size keeps memory figures independent
        out = subprocess.run([sys.executable, __file__, "--url", args.url, "--events", str(size),
                              "--engine", args.engine, "--single"], check=True, capture_output=True, text=True)
        results.append(json.loads(out.stdout.strip().splitlines()[-1]))
        print(json.dumps(results[-1]), flush=True)
    machine = {"os": platform.platform(), "logical_cpus": os.cpu_count(),
               "ram_gb": round(psutil.virtual_memory().total / 2**30, 1), "python": platform.python_version(),
               **{p: version(p) for p in ("SQLAlchemy", "psycopg", "pyspark")}}
    print(json.dumps({"machine": machine, "results": results}, indent=1))
