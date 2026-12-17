import json
from collections import Counter
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import aliased

from zimrecon.db import session_factory, Transaction, Match, SettlementResult

truth = json.loads(Path("/tmp/ground_truth.json").read_text(encoding="utf-8"))

labels_by_pair = {}
for event in truth["events"]:
    for pair in event.get("pairs", []):
        if len(pair) == 2:
            labels_by_pair[(pair[0], pair[1])] = event["label"]

Core = aliased(Transaction, name="core_txn")
Channel = aliased(Transaction, name="channel_txn")

with session_factory()() as db:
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

    actual = {
        (core_id, channel_id)
        for core_id, channel_id, core_source, channel_source in rows
        if core_source == "core"
    }

    missed = sorted(set(labels_by_pair) - actual)

    print("\n=== MISSED PAIRS BY GROUND-TRUTH LABEL ===")
    for label, count in Counter(
        labels_by_pair[pair] for pair in missed
    ).most_common():
        print(f"{label:24} {count:4}")

    print("\n=== DETAILS FOR FIRST 20 MISSED PAIRS ===")
    ids = sorted({source_id for pair in missed[:20] for source_id in pair})

    txns = db.execute(
        select(
            Transaction.source_txn_id,
            Transaction.source,
            Transaction.outcome,
            Transaction.reason,
            Transaction.status,
            Transaction.currency,
            Transaction.amount,
            Transaction.held,
        ).where(Transaction.source_txn_id.in_(ids))
    ).all()

    by_id = {row[0]: row[1:] for row in txns}

    for core_id, channel_id in missed[:20]:
        print(f"\n{labels_by_pair[(core_id, channel_id)]}: {core_id} <-> {channel_id}")
        for source_id in (core_id, channel_id):
            print(f"  {source_id}: {by_id.get(source_id, 'RECORD NOT FOUND')}")

    print("\n=== SETTLEMENT MISMATCH REASONS ===")
    settlement_truth = {
        item["batch_ref"]: item["label"]
        for item in truth["settlements"]
    }

    latest = db.execute(
        select(
            SettlementResult.batch_ref,
            SettlementResult.status,
            SettlementResult.reason,
            SettlementResult.evidence,
        ).order_by(SettlementResult.id.desc())
    ).all()

    seen = set()
    for batch_ref, status, reason, evidence in latest:
        if batch_ref in seen:
            continue
        seen.add(batch_ref)
        label = settlement_truth.get(batch_ref)
        if status != "SETTLED" or label in (
            "fee_error", "partial_posting", "row_rejected"
        ):
            print(f"{batch_ref} | truth={label} | status={status}")
            print(f"  reason={reason}")
            print(f"  evidence={evidence}")
