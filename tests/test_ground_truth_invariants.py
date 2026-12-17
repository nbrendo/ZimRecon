"""Independent invariants for ZimRecon synthetic generator output.

These tests use temporary directories only. They do not connect to a database,
read .env files, or change application source files.
"""
import csv
import json
from collections import Counter
from pathlib import Path

import pytest

from zimrecon.generator import generate


@pytest.mark.parametrize("seed", [1, 2, 3, 7, 42])
def test_reported_record_count_includes_every_csv_row(tmp_path: Path, seed: int) -> None:
    out_dir = tmp_path / f"seed-{seed}"
    result = generate(out_dir, seed=seed, events=250)

    csv_rows = 0
    for path in out_dir.glob("*.csv"):
        with path.open("r", encoding="utf-8", newline="") as handle:
            csv_rows += sum(1 for _ in csv.DictReader(handle))

    # The generator's public count should agree with all generated CSV rows,
    # including FX rates. This is expected to expose the known +FX omission.
    assert result["records"] == csv_rows


@pytest.mark.parametrize("seed", [1, 2, 3, 7, 42])
def test_ground_truth_pairs_reference_records_and_have_consistent_shape(
    tmp_path: Path, seed: int
) -> None:
    out_dir = tmp_path / f"truth-{seed}"
    generate(out_dir, seed=seed, events=250)
    truth = json.loads((out_dir / "ground_truth.json").read_text(encoding="utf-8"))

    assert len(truth["events"]) == 250
    assert all(event.get("event_id") and event.get("label") for event in truth["events"])

    for event in truth["events"]:
        # Each pair is [core source transaction ID, channel source transaction ID].
        record_sources = Counter(source for source, _source_id in event["records"])
        record_ids = {source_id for _source, source_id in event["records"]}
        for pair in event["pairs"]:
            assert isinstance(pair, list) and len(pair) == 2
            core_id, channel_id = pair
            assert core_id in record_ids
            assert channel_id in record_ids
            assert record_sources["core"] >= 1
            assert record_sources[event["channel"]] >= 1


def test_same_seed_produces_same_ground_truth(tmp_path: Path) -> None:
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"

    generate(first_dir, seed=42, events=100)
    generate(second_dir, seed=42, events=100)

    first = json.loads((first_dir / "ground_truth.json").read_text(encoding="utf-8"))
    second = json.loads((second_dir / "ground_truth.json").read_text(encoding="utf-8"))
    assert first == second
