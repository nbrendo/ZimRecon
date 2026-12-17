"""Exception queue: engine synchronisation and the controlled human workflow."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .db import ExceptionCase, Match, Transaction, Decision, now

OPEN_STATES = ("OPEN", "ASSIGNED", "INVESTIGATING", "ESCALATED", "REOPENED")
ACTIONS = {  # action -> (allowed current states, resulting state)
    "assign": (OPEN_STATES, "ASSIGNED"),
    "investigate": (("OPEN", "ASSIGNED", "ESCALATED", "REOPENED"), "INVESTIGATING"),
    "escalate": (("OPEN", "ASSIGNED", "INVESTIGATING", "REOPENED"), "ESCALATED"),
    "resolve": (OPEN_STATES, "RESOLVED_WITH_EVIDENCE"),
    "reopen": (("RESOLVED_WITH_EVIDENCE", "CLOSED_BY_ENGINE"), "REOPENED"),
}


class WorkflowError(Exception):
    pass


def severity(category: str, age_days: int, lateness_days: int) -> str:
    if category in ("PENDING_COUNTERPART", "REVERSAL_PENDING"):
        return "LOW" if age_days <= lateness_days else "HIGH"
    return "MEDIUM" if category in ("DUPLICATE_SUSPECTED", "MANUAL_REVIEW") else "HIGH"


def sync(session: Session, wanted: dict[str, dict], run_id: str, protected: set[str]) -> dict[str, int]:
    """Create, update and close cases to mirror the run. Human resolutions are left alone."""
    existing = {c.key: c for c in session.scalars(select(ExceptionCase))}
    events, counts = [], {"opened": 0, "updated": 0, "closed": 0}

    def log(case, action, **detail):
        events.append(audit.event(action, "exception", case.id, key=f"{run_id}:{case.id}:{action}",
                                  detail={"run_id": run_id, **detail}))

    new = []
    for key, spec in wanted.items():
        case = existing.get(key)
        if case is None:
            new.append(ExceptionCase(key=key, status="OPEN", **spec))
            continue
        changed = {f: spec[f] for f in ("severity", "reason") if getattr(case, f) != spec[f]}
        if case.status == "CLOSED_BY_ENGINE":
            case.status = "REOPENED"
            changed["status"] = "REOPENED"
        if changed:
            for name, value in spec.items():
                setattr(case, name, value)
            case.last_updated = now()
            counts["updated"] += 1
            log(case, "EXCEPTION_UPDATED", **changed)
    for key, case in existing.items():
        if key not in wanted and case.status in OPEN_STATES and not protected.intersection(case.txn_uids):
            previous, case.status, case.last_updated = case.status, "CLOSED_BY_ENGINE", now()
            counts["closed"] += 1
            log(case, "EXCEPTION_CLOSED", previous=previous)
    session.add_all(new)
    session.flush()
    for case in new:
        log(case, "EXCEPTION_OPENED", category=case.category, reason=case.reason)
    counts["opened"] = len(new)
    audit.record(session, events)
    return counts


def act(session: Session, case_id: int, action: str, actor: str, *, note: str = "", evidence: str = "",
        assignee: str = "") -> ExceptionCase:
    case = session.get(ExceptionCase, case_id, with_for_update=True)
    if case is None:
        raise LookupError("exception not found")
    if action not in ACTIONS:
        raise WorkflowError(f"unknown action {action!r}")
    allowed, target = ACTIONS[action]
    if case.status not in allowed:
        raise WorkflowError(f"cannot {action} an exception in state {case.status}")
    if action == "assign" and not assignee.strip():
        raise WorkflowError("assignee is required")
    if action == "resolve" and (len(note.strip()) < 10 or not evidence.strip()):
        raise WorkflowError("resolution needs a note (10+ characters) and an evidence reference")
    if action == "reopen" and not note.strip():
        raise WorkflowError("reopening needs a note")
    previous, case.status, case.last_updated = case.status, target, now()
    if action == "assign":
        case.assignee = assignee.strip()
    if action == "resolve":
        case.resolution_notes = note.strip()
    audit.record(session, [audit.event(
        f"EXCEPTION_{action.upper()}", "exception", case.id, actor=actor, actor_type="HUMAN",
        detail={"from": previous, "to": target, "note": note, "evidence": evidence, "assignee": assignee})])
    return case


def unmatch(session: Session, match_id: int, actor: str, reason: str) -> None:
    """Human reversal of a match. Both records are held from automatic re-matching."""
    found = session.get(Match, match_id, with_for_update=True)
    if found is None:
        raise LookupError("match not found")
    if not found.active:
        raise WorkflowError("match is already inactive")
    if len(reason.strip()) < 10:
        raise WorkflowError("a reason of at least 10 characters is required")
    found.active = False
    pair = [session.get(Transaction, found.core_uid), session.get(Transaction, found.channel_uid)]
    for txn, other in zip(pair, reversed(pair)):
        txn.outcome, txn.reason, txn.held = "MANUAL_REVIEW", f"UNMATCHED_BY_{actor}", True
        txn.counterpart_uid = other.uid
        session.add(Decision(run_id=None, txn_uid=txn.uid, outcome=txn.outcome, reason=txn.reason,
                             counterpart_uid=other.uid))
    core = pair[0]
    session.add(ExceptionCase(
        key=f"unmatch:{found.id}", category="MANUAL_REVIEW", severity="HIGH", status="OPEN",
        currency=core.currency, amount=core.amount, counterpart_amount=pair[1].amount,
        txn_uids=[t.uid for t in pair], batch_ids=sorted({t.batch_id for t in pair}),
        rules_version="manual", reason="UNMATCHED_BY_OPERATOR", evidence={"match_id": found.id, "note": reason}))
    audit.record(session, [audit.event("MATCH_REVERSED", "match", found.id, actor=actor, actor_type="HUMAN",
                                       detail={"reason": reason})])
