import json
from collections import defaultdict
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import aliased

from zimrecon.db import session_factory, Transaction, Match

truth = json.loads(
    Path("/tmp/ground_truth.json").read_text(encoding="utf-8")
)

pairs_by_label = defaultdict(set)
for event in truth["events"]:
    for pair in event.get("pairs", []):
        if len(pair) == 2:
            pairs_by_label[event["label"]].add(tuple(pair))

Core = aliased(Transaction, name="core_txn")
Channel = aliased(Transaction, name="channel_txn")

with session_factory()() as db:
    rows = db.execute(
        select(
            Core.source_txn_id,
            Channel.source_txn_id,
            Core.source,
        )
        .select_from(Match)
        .join(Core, Match.core_uid == Core.uid)
        .join(Channel, Match.channel_uid == Channel.uid)
        .where(Match.active.is_(True))
    ).all()

actual = {
    (core_id, channel_id)
    for core_id, channel_id, source in rows
    if source == "core"
}

print("\n=== PAIR PERFORMANCE BY GROUND-TRUTH LABEL ===")
print(f"{'LABEL':24} {'EXPECTED':>9} {'MATCHED':>9} {'MISSED':>8} {'RECALL':>9}")
print("-" * 64)

total_expected = 0
total_matched = 0

for label in sorted(pairs_by_label):
    expected = pairs_by_label[label]
    matched = expected & actual
    missed = expected - actual

    total_expected += len(expected)
    total_matched += len(matched)

    recall = 100 * len(matched) / len(expected) if expected else 0
    print(
        f"{label:24} {len(expected):9} {len(matched):9} "
        f"{len(missed):8} {recall:8.2f}%"
    )

print("-" * 64)
print(
    f"{'ALL LABELS':24} {total_expected:9} {total_matched:9} "
    f"{total_expected-total_matched:8} "
    f"{100*total_matched/total_expected if total_expected else 0:8.2f}%"
)

clean_pairs = pairs_by_label.get("clean", set())
if clean_pairs:
    clean_matched = clean_pairs & actual
    print("\n=== CLEAN-PAIR METRIC ===")
    print(f"Clean expected pairs: {len(clean_pairs)}")
    print(f"Clean matched pairs:  {len(clean_matched)}")
    print(f"Clean missed pairs:   {len(clean_pairs - clean_matched)}")
    print(f"Clean recall:         {100*len(clean_matched)/len(clean_pairs):.2f}%")
else:
    print("\nNo event label named 'clean'; inspect the label table above.")
