"""Database integration: idempotency, late files, rollback, audit, workflow, ground truth."""
import json
from datetime import date

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from zimrecon import exceptions, ingestion, reconcile, reporting
from zimrecon.cli import ingest_directory
from zimrecon.db import (AuditEvent, Batch, Decision, ExceptionCase, Match, RawRecord, Run, Transaction)
from zimrecon.evaluate import evaluate
from zimrecon.feeds import FEEDS
from zimrecon.generator import generate

HEADER = ",".join(FEEDS["zipit"].header)
ROW = "Z1,REF0001,P2P,10.00,USD,2026-11-02T10:00:00+02:00,ZRACC1,BR001,00,"


def count(sessions, model, *where):
    with sessions() as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


def send(sessions, *lines, name="zipit_20261102.csv", header=HEADER, **kwargs):
    content = ("\n".join([header, *lines]) + "\n").encode()
    return ingestion.ingest(sessions, content, name, "zipit", **kwargs)


def test_duplicate_file_is_recorded_once(db):
    first = send(db, ROW)
    again, third = send(db, ROW), send(db, ROW)
    assert not first["duplicate_file"] and again["duplicate_file"] and third["id"] == first["id"]
    assert count(db, Transaction) == 1 and count(db, RawRecord) == 1
    assert count(db, AuditEvent, AuditEvent.action == "DUPLICATE_FILE") == 1


def test_rejected_and_malformed_rows_are_preserved(db):
    result = send(db, ROW, ROW.replace("10.00", "abc"), "too,few")
    assert (result["total_rows"], result["accepted_rows"], result["rejected_rows"]) == (3, 1, 2)
    with db() as s:
        report = reporting.report_csv(s, "rejected")
    assert "invalid_amount" in report and "malformed_row" in report


def test_schema_violation_fails_the_batch_with_a_message(db):
    result = send(db, "a,b", header="x,y")
    assert result["status"] == "FAILED" and "schema violation" in result["error"]
    assert count(db, RawRecord) == 0


def test_write_failure_rolls_back_and_retry_succeeds(db, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("disk full")

    with monkeypatch.context() as m:
        m.setattr(ingestion.audit, "event", _fail_on("BATCH_INGESTED", ingestion.audit.event))
        assert send(db, ROW)["status"] == "FAILED"
    assert count(db, RawRecord) == 0 and count(db, Transaction) == 0
    retried = send(db, ROW)
    assert retried["status"] == "COMPLETED" and count(db, Batch) == 1 and count(db, Transaction) == 1


def _fail_on(action, real):
    def wrapper(name, *args, **kwargs):
        if name == action:
            raise RuntimeError("injected failure")
        return real(name, *args, **kwargs)
    return wrapper


def test_database_protects_evidence_and_matches(db):
    send(db, ROW)
    for statement in ("UPDATE raw_records SET accepted = false", "DELETE FROM audit_events",
                      "TRUNCATE audit_events"):
        with pytest.raises(DBAPIError, match="append-only"), db.begin() as s:
            s.execute(text(statement))
    with db() as s:
        uid = s.scalar(select(Transaction.uid))
    run = reconcile.run(db, date(2026, 11, 3))
    with pytest.raises(IntegrityError), db.begin() as s:
        for _ in range(2):
            s.add(Match(run_id=run["id"], core_uid=uid, channel_uid=uid, method="X", rule_id="X", score=1,
                        evidence={}))


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    directory = tmp_path_factory.mktemp("data")
    generate(directory, events=1500, days=5, late_file_rate=0.2)
    return directory


def test_late_files_reruns_and_ground_truth(db, data):
    ingest_directory(db, data, until="2026-11-04")
    early = reconcile.run(db, date(2026, 11, 4))
    pending = count(db, Transaction, Transaction.outcome == "PENDING_COUNTERPART")
    assert pending > 0

    ingest_directory(db, data)
    final = reconcile.run(db, date(2026, 11, 30))
    assert count(db, Transaction, Transaction.outcome == "PENDING_COUNTERPART") < pending
    with db() as s:  # earlier decisions are kept when a late counterpart arrives
        history = s.execute(select(Decision.txn_uid).where(Decision.outcome.like("MATCHED%"),
                            Decision.run_id == final["id"])).scalars().all()
        assert any(s.scalar(select(func.count()).select_from(Decision).where(Decision.txn_uid == u)) > 1
                   for u in history[:200])

    sizes = [count(db, m) for m in (Transaction, Match, Decision, ExceptionCase, AuditEvent, Run)]
    ingest_directory(db, data)
    again = reconcile.run(db, date(2026, 11, 30))
    assert again["reused"] and again["id"] == final["id"] != early["id"]
    after = [count(db, m) for m in (Transaction, Match, Decision, ExceptionCase, AuditEvent, Run)]
    assert after[:4] == sizes[:4] and after[5] == sizes[5]
    # A redelivered file adds one DUPLICATE_FILE event the first time, and none afterwards.
    ingest_directory(db, data)
    assert count(db, AuditEvent) == after[4]

    score = evaluate(db, data / "ground_truth.json")
    assert score["false_matches_wrong_counterpart"] == 0 and score["false_matches_needing_review"] == 0
    assert score["missed_matches"] == 0, score["missed_by_label"]
    assert score["settlement_disagreements"] == []


def test_workflow_unmatch_and_metrics(db, data):
    ingest_directory(db, data)
    reconcile.run(db, date(2026, 11, 30))
    with db.begin() as s:
        case = s.scalar(select(ExceptionCase).where(ExceptionCase.category == "AMOUNT_MISMATCH").limit(1))
        uid = case.txn_uids[0]
        with pytest.raises(exceptions.WorkflowError):
            exceptions.act(s, case.id, "resolve", "ana", note="short", evidence="x")
        exceptions.act(s, case.id, "assign", "ana", assignee="ana")
        exceptions.act(s, case.id, "investigate", "ana")
        exceptions.act(s, case.id, "resolve", "ana", note="Confirmed fee posted separately", evidence="TICKET-1")
        with pytest.raises(exceptions.WorkflowError):
            exceptions.act(s, case.id, "escalate", "ana")
        case_id = case.id
    reconcile.run(db, date(2026, 12, 1))
    with db() as s:
        assert s.get(ExceptionCase, case_id).status == "RESOLVED_WITH_EVIDENCE"
        assert s.get(Transaction, uid).outcome == "AMOUNT_MISMATCH"  # resolution is not a match
    with db.begin() as s:
        assert exceptions.act(s, case_id, "reopen", "ana", note="new statement").status == "REOPENED"
        found = s.scalar(select(Match).where(Match.active).limit(1))
        exceptions.unmatch(s, found.id, "ops", "Customer disputes this pairing")
        held = found.core_uid
    reconcile.run(db, date(2026, 12, 2))
    with db() as s:
        assert s.get(Transaction, held).outcome == "MANUAL_REVIEW"
        assert s.scalar(select(ExceptionCase.status).where(ExceptionCase.key == f"unmatch:{found.id}")) == "OPEN"
        humans = set(s.scalars(select(AuditEvent.action).where(AuditEvent.actor_type == "HUMAN")))
        assert {"EXCEPTION_RESOLVE", "EXCEPTION_REOPEN", "MATCH_REVERSED"} <= humans
        summary = reporting.summary(s)
    assert summary["eligible_records"] == summary["matched_records"] + summary["unmatched_records"]
    assert summary["matched_records"] == 2 * count(db, Match, Match.active)
    assert sum(r["records"] for r in summary["by_source_currency"]) == count(
        db, Transaction, Transaction.txn_type != "SETTLEMENT", Transaction.outcome != "NOT_ELIGIBLE")
