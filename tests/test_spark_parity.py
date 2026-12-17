"""The Spark engine must agree with the reference implementation row for row."""
import csv
import shutil

import pytest

from zimrecon.feeds import FEEDS
from zimrecon.generator import generate
from zimrecon.validation import standardise

pyspark = pytest.importorskip("pyspark")
pytestmark = pytest.mark.skipif(shutil.which("java") is None, reason="Java is not installed")


def test_parity_on_generated_and_hostile_rows(tmp_path):
    from zimrecon.spark_engine import standardise_many

    generate(tmp_path, events=400, days=2)
    for source, feed in FEEDS.items():
        rows = []
        for path in sorted(tmp_path.glob(f"{source}_2*.csv")):
            with path.open(encoding="utf-8", newline="") as handle:
                rows += list(csv.DictReader(handle))
        good = rows[0]
        for column in feed.columns.values():
            for bad in ("", "??", "-1", "1.001", "1.500", "0", "2026-02-30 10:00:00", "31/02/2026 10:00:00",
                        "20261301000000", "99999999999999999999"):
                rows.append({**good, column: bad})
        expected = [standardise(source, r) for r in rows]
        actual = standardise_many(source, rows)
        for row, left, right in zip(rows, expected, actual, strict=True):
            assert left == right, (source, row)
