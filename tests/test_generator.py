import json

from zimrecon.generator import generate


def read(directory):
    return {p.name: p.read_bytes() for p in sorted(directory.iterdir())}


def test_same_seed_same_bytes_and_anomalies_are_labelled(tmp_path):
    generate(tmp_path / "a", events=600, days=3)
    generate(tmp_path / "b", events=600, days=3)
    generate(tmp_path / "c", events=600, days=3, seed=43)
    assert read(tmp_path / "a") == read(tmp_path / "b") != read(tmp_path / "c")
    truth = json.loads((tmp_path / "a" / "ground_truth.json").read_text())
    labels = {e["label"] for e in truth["events"]}
    assert {"clean", "missing_in_core", "amount_mismatch", "duplicate_channel", "reference_typo"} <= labels


def test_anomaly_rates_are_configurable(tmp_path):
    generate(tmp_path, events=200, anomaly_rates={k: 0 for k in
             __import__("zimrecon.generator").generator.DEFAULTS["anomaly_rates"]}, failure_rate=0)
    truth = json.loads((tmp_path / "ground_truth.json").read_text())
    assert {e["label"] for e in truth["events"]} == {"clean"}
