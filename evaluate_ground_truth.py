import json
from collections import Counter
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from zimrecon.db import session_factory, Transaction, Match, SettlementResult

ground_truth = json.loads(
    Path("/tmp/ground_truth.json").read_text(encoding="utf-8")
)

# Expected pairs from the generator's labelled ground truth.
expected_pairs = set()
for event in ground_truth["events"]:
    for pair in event.get("pairs", []):
        if len(pair) == 2:
            expected_pairs.add((pair[0], pair[1]))

Core = aliased(Transaction)
Channel = aliased(Transaction)

with session_factory()() as db:
    # Only active matches count as current reconciliation decisions.
    rows = db.execute(
        select(
            Core.source_txn_id,
            Channel.source_txn_id,
            Core.source,
            Channel.source,
        )
        .select_from(Match)
        .join(Core, Match.core_uid == Core.uid)
        .join(Channel, Match.channel_uid == Channel.uid)
        .where(Match.active.is_(True))
    ).all()

    actual_pairs = {
        (core_id, channel_id)
        for core_id, channel_id, core_source, channel_source in rows
        if core_source == "core"
    }

    # Latest persisted settlement result per batch reference.
    latest_ids = (
        select(
            SettlementResult.batch_ref,
            func.max(SettlementResult.id).label("latest_id"),
        )
        .group_by(SettlementResult.batch_ref)
        .subquery()
    )

    settlement_rows = db.execute(
        select(
            SettlementResult.batch_ref,
            SettlementResult.status,
            SettlementResult.reason,
        )
        .join(
            latest_ids,
            SettlementResult.id == latest_ids.c.latest_id,
        )
    ).all()

correct_pairs = expected_pairs & actual_pairs
missed_pairs = expected_pairs - actual_pairs
unexpected_pairs = actual_pairs - expected_pairs

print("\n=== TRANSACTION MATCH EVALUATION ===")
print(f"Expected ground-truth pairs: {len(expected_pairs)}")
print(f"Active database matches:     {len(actual_pairs)}")
print(f"Correct expected pairs:      {len(correct_pairs)}")
print(f"Expected pairs not matched:  {len(missed_pairs)}")
print(f"Matches outside expected set:{len(unexpected_pairs)}")

if actual_pairs:
    print(
        "Strict pair precision:       "
        f"{100 * len(correct_pairs) / len(actual_pairs):.2f}%"
    )
else:
    print("Strict pair precision:       N/A (no active matches)")

if expected_pairs:
    print(
        "Ground-truth pair recall:    "
        f"{100 * len(correct_pairs) / len(expected_pairs):.2f}%"
    )
else:
    print("Ground-truth pair recall:    N/A (no expected pairs)")

print("\nSample expected pairs not matched:")
for pair in sorted(missed_pairs)[:10]:
    print(" ", pair)

print("\nSample active matches outside expected set:")
for pair in sorted(unexpected_pairs)[:10]:
    print(" ", pair)

print("\n=== SETTLEMENT EVALUATION ===")
truth_by_batch = {
    item["batch_ref"]: item["label"]
    for item in ground_truth["settlements"]
}
results_by_batch = {
    batch_ref: (status, reason)
    for batch_ref, status, reason in settlement_rows
}

print(f"Ground-truth settlement cases: {len(truth_by_batch)}")
print(f"Persisted latest results:      {len(results_by_batch)}")

label_status = Counter()
missing_results = []
for batch_ref, label in truth_by_batch.items():
    result = results_by_batch.get(batch_ref)
    if result is None:
        missing_results.append(batch_ref)
        label_status[(label, "NO_RESULT")] += 1
    else:
        label_status[(label, result[0])] += 1

print("\nGround-truth label vs settlement status:")
for (label, status), count in sorted(label_status.items()):
    print(f"  {label:24} -> {status:24} {count}")

if missing_results:
    print("\nSettlement cases with no persisted result:")
    for batch_ref in missing_results[:15]:
        print(" ", batch_ref)

print("\nSettlement statuses across all latest results:")
for status, count in sorted(Counter(
    status for status, reason in results_by_batch.values()
).items()):
    print(f"  {status:24} {count}")

print("\n=== EVALUATION NOTES ===")
print("These are strict source-ID pair comparisons, not a claim of")
print("overall model accuracy. Review unmatched and unexpected pairs,")
print("especially for synthetic anomaly events, before interpreting metrics.")
