"""One reconciliation run: load, decide, persist, all in a single transaction."""
import hashlib
import time
import uuid
from collections import Counter, defaultdict
from datetime import date

from sqlalchemy import insert, select, text, update

from . import audit, exceptions, matching, settlement
from .db import (Batch, Candidate, Decision, FxRate, Match, Run, SettlementResult, SettlementStatement,
                 Transaction, now)
from .rules import load_rules, rules_hash

LOCK_ID = 72_417_001
CASE_OUTCOMES = set(matching.OUTCOMES) - set(matching.MATCHED) - {"NOT_ELIGIBLE"}


def _chunks(items: list, size: int = 5000):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def run_info(run: Run, reused: bool = False) -> dict:
    return {"id": run.id, "as_of": run.as_of.isoformat(), "status": run.status, "actor": run.actor,
            "rules_version": run.rules_version, "rules_hash": run.rules_hash,
            "started_at": run.started_at, "finished_at": run.finished_at, "summary": run.summary,
            "reused": reused}


def run(sessions, as_of: date, *, actor: str = "system", actor_type: str = "SYSTEM", rules: dict | None = None,
        timings: dict | None = None) -> dict:
    """Same inputs, rules and as_of date -> the existing run is returned unchanged."""
    rules = rules or load_rules()
    with sessions.begin() as session:
        session.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": LOCK_ID})
        checksums = session.execute(select(Batch.source, Batch.checksum).where(Batch.status == "COMPLETED")
                                    .order_by(Batch.source, Batch.checksum)).all()
        fingerprint = hashlib.sha256(f"{rules_hash(rules)}|{as_of}|{[tuple(c) for c in checksums]}".encode()).hexdigest()
        previous = session.scalar(select(Run).where(Run.fingerprint == fingerprint))
        if previous:
            return run_info(previous, reused=True)

        started = time.perf_counter()
        current = Run(id=uuid.uuid4().hex, fingerprint=fingerprint, as_of=as_of, rules_version=rules["version"],
                      rules_hash=rules_hash(rules), rules_snapshot=rules, actor=actor, status="RUNNING", summary={})
        session.add(current)
        session.flush()

        rows = session.execute(select(Transaction.__table__)).all()
        by_uid = {r.uid: r for r in rows}
        consumed = set()
        for core_uid, channel_uid in session.execute(select(Match.core_uid, Match.channel_uid).where(Match.active)):
            consumed |= {core_uid, channel_uid}
        held = {r.uid for r in rows if r.held}
        rates = [dict(r._mapping) for r in session.execute(select(FxRate.__table__))]
        fields = matching.Txn.__dataclass_fields__
        txns = [matching.Txn(**{f: getattr(r, f) for f in fields}) for r in rows]
        loaded = time.perf_counter()
        result = matching.match(txns, rules, rates, frozenset(consumed | held))
        matched_at = time.perf_counter()

        # Decision history: append only what changed.
        history, updates = [], []
        for uid, d in result.decisions.items():
            old = by_uid[uid]
            if (old.outcome, old.reason, old.counterpart_uid) == (d.outcome, d.reason, d.counterpart):
                continue
            if not matching.transition_allowed(old.outcome, d.outcome):
                raise RuntimeError(f"illegal transition {old.outcome} -> {d.outcome} for {uid}")
            history.append({"run_id": current.id, "txn_uid": uid, "outcome": d.outcome, "reason": d.reason,
                            "counterpart_uid": d.counterpart, "created_at": now()})
            updates.append({"uid": uid, "outcome": d.outcome, "reason": d.reason, "counterpart_uid": d.counterpart})
        matches = [{"run_id": current.id, "core_uid": p.core, "channel_uid": p.channel, "method": p.method,
                    "rule_id": p.rule_id, "score": p.score, "evidence": p.evidence, "active": True,
                    "created_at": now()} for p in result.matches]
        for model, items in ((Decision, history), (Match, matches),
                             (Candidate, [{"run_id": current.id, **c} for c in result.candidates])):
            for chunk in _chunks(items):
                session.execute(insert(model), chunk)
        for chunk in _chunks(updates):
            session.execute(update(Transaction), chunk)
        audit.record(session, [audit.event(
            "MATCH_CREATED", "transaction", p.core, key=f"match:{current.id}:{p.core}",
            detail={"run_id": current.id, "channel_uid": p.channel, "rule": p.rule_id}) for p in result.matches])

        wanted = {}
        lateness = rules["lateness_days"]

        def add_case(category, members, reason, currency, amount, other=None, key=None, evidence=None, day=None):
            age = (as_of - (day or min(m.business_date for m in members))).days
            wanted[key or matching.group_key(category, [m.uid for m in members])] = {
                "category": category, "severity": exceptions.severity(category, age, lateness), "currency": currency,
                "amount": amount, "counterpart_amount": other, "txn_uids": sorted(m.uid for m in members),
                "batch_ids": sorted({m.batch_id for m in members}), "rules_version": rules["version"],
                "reason": reason, "evidence": evidence or {}}

        seen = set()
        for d in result.decisions.values():
            if d.outcome not in CASE_OUTCOMES or (d.outcome, d.group) in seen:
                continue
            seen.add((d.outcome, d.group))
            members = sorted((by_uid[u] for u in d.group), key=lambda r: (r.source != "core", r.uid))
            add_case(d.outcome, members, d.reason, members[0].currency, members[0].amount,
                     members[1].amount if len(members) == 2 else None)

        settlement_counts = _settlements(session, current.id, rows, result, rules, add_case)
        case_counts = exceptions.sync(session, wanted, current.id, held)

        current.summary = {
            "records_considered": len(result.decisions), "new_matches": len(matches),
            "changed_decisions": len(history), "outcomes": dict(Counter(d.outcome for d in result.decisions.values())),
            "settlements": settlement_counts, "exceptions": case_counts,
        }
        current.status, current.finished_at = "COMPLETED", now()
        audit.record(session, [audit.event("RUN_COMPLETED", "run", current.id, key=f"run:{current.id}",
                                           actor=actor, actor_type=actor_type,
                                           detail={"as_of": as_of.isoformat(), "rules_hash": current.rules_hash,
                                                   "summary": current.summary})])
    if timings is not None:
        timings.update(load=loaded - started, match=matched_at - loaded, write=time.perf_counter() - matched_at)
    return run_info(current)


def _settlements(session, run_id, rows, result, rules, add_case) -> dict:
    channel_txns, postings, statements = defaultdict(list), defaultdict(list), defaultdict(list)
    duplicates = {u for u, d in result.decisions.items() if d.outcome == "DUPLICATE_SUSPECTED"}
    for r in rows:
        if r.txn_type == "SETTLEMENT" and r.source == "core" and r.status == "SUCCESS":
            postings[r.settlement_batch].append(r)
        elif (r.source != "core" and r.settlement_batch and r.status == "SUCCESS" and r.uid not in duplicates
              and r.outcome != "DUPLICATE_SUSPECTED"):
            channel_txns[r.settlement_batch].append(r)
    for s in session.execute(select(SettlementStatement.__table__)):
        statements[s.batch_ref].append(s)

    latest = {s.batch_ref: s for s in session.scalars(select(SettlementResult).order_by(SettlementResult.id))}
    counts, outcome_updates, events = Counter(), [], []
    for ref in sorted(set(channel_txns) | set(postings) | set(statements)):
        anchor = (statements[ref] or channel_txns[ref] or postings[ref])[0]
        if not ref or anchor.channel not in rules["settlement"]:
            for p in postings[ref]:  # never leave a ledger posting without an outcome
                outcome_updates.append({"uid": p.uid, "outcome": "MANUAL_REVIEW", "reason": "NO_SETTLEMENT_RULE"})
                add_case("MANUAL_REVIEW", [p], "NO_SETTLEMENT_RULE", p.currency, p.amount)
            continue
        o = settlement.evaluate(ref, anchor.channel, anchor.currency, channel_txns[ref], statements[ref],
                                postings[ref], rules)
        counts[o.status] += 1
        outcome_updates += [{"uid": p.uid, "outcome": o.status, "reason": o.reason} for p in postings[ref]
                            if p.outcome != o.status]
        before = latest.get(ref)
        if not before or (before.status, before.reason, before.net, before.posted) != (o.status, o.reason, o.net, o.posted):
            session.add(SettlementResult(run_id=run_id, **o.__dict__))
            events.append(audit.event("SETTLEMENT_DECIDED", "settlement", ref, key=f"stl:{run_id}:{ref}",
                                      detail={"status": o.status, "reason": o.reason, "run_id": run_id}))
        if o.status != "SETTLED":
            members = postings[ref]
            dated = channel_txns[ref] or postings[ref]
            day = min(t.business_date for t in dated) if dated else statements[ref][0].settlement_date
            category = "PENDING_COUNTERPART" if o.status == "PENDING_COUNTERPART" else "SETTLEMENT_MISMATCH"
            add_case(category, members, o.reason, o.currency, o.net, o.posted,
                     key=matching.group_key("STL" + category, [ref]),
                     evidence={"batch_ref": ref, **o.evidence}, day=day)
    for chunk in _chunks(outcome_updates):
        session.execute(update(Transaction), chunk)
    audit.record(session, events)
    return dict(counts)
