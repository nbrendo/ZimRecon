"""Score automated matches against the labelled ground truth."""
import json
from collections import Counter, defaultdict
from pathlib import Path

from sqlalchemy import select

from .db import Match, SettlementResult, Transaction

# Labels whose pairs a correct engine should reconcile without a human.
AUTO_LABELS = {"clean", "timestamp_offset", "reference_typo", "reversal", "refund", "fx_valid",
               "duplicate_channel", "duplicate_core", "reversal_missing_core"}


def evaluate(sessions, truth_path: str | Path) -> dict:
    truth = json.loads(Path(truth_path).read_text(encoding="utf-8"))
    expected, labels, label_of = set(), {}, {}
    for event in truth["events"]:
        for core_id, channel_id in event["pairs"]:
            labels[core_id, channel_id] = event["label"]
            if event["label"] in AUTO_LABELS:
                expected.add((core_id, channel_id))
        for _, source_id in event["records"]:
            label_of[source_id] = event["label"]
    with sessions() as session:
        ids = dict(session.execute(select(Transaction.uid, Transaction.source_txn_id)).all())
        predicted = {(ids[c], ids[h]) for c, h in
                     session.execute(select(Match.core_uid, Match.channel_uid).where(Match.active))}
        outcomes = defaultdict(Counter)
        for source_id, outcome, kind in session.execute(
                select(Transaction.source_txn_id, Transaction.outcome, Transaction.txn_type)):
            if kind != "SETTLEMENT" and source_id in label_of:
                outcomes[label_of[source_id]][str(outcome)] += 1
        status = {r.batch_ref: r.status
                  for r in session.scalars(select(SettlementResult).order_by(SettlementResult.id))}
    wrong_settlements = []
    for item in truth["settlements"]:
        want = {"clean": "SETTLED", "split_posting": "SETTLED", "fee_error": "SETTLEMENT_MISMATCH",
                "row_rejected": "SETTLEMENT_MISMATCH", "partial_posting":
                "PARTIALLY_SETTLED" if item["channel"] == "card" else "SETTLEMENT_MISMATCH"}[item["label"]]
        if status.get(item["batch_ref"]) != want:
            wrong_settlements.append([item["batch_ref"], item["label"], status.get(item["batch_ref"])])
    true_positive = predicted & expected
    false = predicted - expected
    return {
        "expected_auto_pairs": len(expected), "predicted_pairs": len(predicted),
        "correct": len(true_positive),
        "false_matches_wrong_counterpart": len({p for p in false if p not in labels}),
        "false_matches_needing_review": len({p for p in false if p in labels}),
        "missed_matches": len(expected - predicted),
        "precision": round(len(true_positive) / len(predicted), 6) if predicted else None,
        "recall": round(len(true_positive) / len(expected), 6) if expected else None,
        "settlement_batches": len(truth["settlements"]), "settlement_disagreements": wrong_settlements,
        "missed_by_label": dict(Counter(labels[p] for p in expected - predicted)),
        "outcomes_by_label": {k: dict(v) for k, v in sorted(outcomes.items())},
    }
