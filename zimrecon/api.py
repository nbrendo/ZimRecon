"""Operational API. Roles: viewer (read) < analyst (investigate) < operator (ingest, run, unmatch)."""
import logging
import secrets
from datetime import date
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Response, Security, UploadFile
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field
from sqlalchemy import select, text

from . import exceptions, ingestion, reconcile, reporting
from .config import api_keys
from .db import (AuditEvent, Batch, Candidate, Decision, ExceptionCase, Match, RawRecord, Run, Transaction,
                 session_factory)
from .feeds import ALL_SOURCES

app = FastAPI(title="ZimRecon (synthetic data only)", version="1.0")
header = APIKeyHeader(name="X-API-Key", auto_error=False)
RANK = {"viewer": 0, "analyst": 1, "operator": 2}
Limit = Query(50, ge=1, le=200)
Offset = Query(0, ge=0)


def sessions():
    return session_factory()


def require(role: str):
    def check(key: str | None = Security(header)) -> str:
        for known, (name, held) in api_keys().items():
            if key and secrets.compare_digest(key.encode(), known.encode()):
                if RANK[held] < RANK[role]:
                    raise HTTPException(403, f"requires the {role} role")
                return name
        raise HTTPException(401, "missing or invalid API key")
    return check


viewer, analyst, operator = require("viewer"), require("analyst"), require("operator")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready(db=Depends(sessions)):
    try:
        with db() as s:
            s.execute(text("SELECT 1 FROM batches LIMIT 1"))
    except Exception:
        logging.exception("readiness check failed")
        raise HTTPException(503, "database unavailable or not migrated") from None
    return {"status": "ready"}


@app.post("/batches", status_code=201)
def submit_batch(response: Response, source: str = Form(...), file: UploadFile = File(...),
                 actor: str = Depends(operator), db=Depends(sessions)):
    if source not in ALL_SOURCES:
        raise HTTPException(422, f"source must be one of {ALL_SOURCES}")
    content = file.file.read(ingestion.MAX_BYTES + 1)
    if len(content) > ingestion.MAX_BYTES:
        raise HTTPException(413, "file too large")
    result = ingestion.ingest(db, content, file.filename or "upload.csv", source, actor=actor,
                              actor_type="HUMAN")
    if result["duplicate_file"]:
        response.status_code = 200
    elif result["status"] == "FAILED":
        response.status_code = 422
    return result


@app.get("/batches")
def list_batches(status: Literal["COMPLETED", "FAILED"] | None = None, limit: int = Limit, offset: int = Offset,
                 actor: str = Depends(viewer), db=Depends(sessions)):
    with db() as s:
        return reporting.rows(s, Batch, where=[Batch.status == status] if status else [],
                              order=Batch.received_at.desc(), limit=limit, offset=offset)


@app.get("/batches/{batch_id}")
def get_batch(batch_id: str, actor: str = Depends(viewer), db=Depends(sessions)):
    with db() as s:
        found = reporting.rows(s, Batch, where=[Batch.id == batch_id])
    if not found:
        raise HTTPException(404, "batch not found")
    return found[0]


@app.get("/rejected")
def rejected(batch_id: str | None = None, limit: int = Limit, offset: int = Offset,
             actor: str = Depends(viewer), db=Depends(sessions)):
    where = [RawRecord.accepted.is_(False)] + ([RawRecord.batch_id == batch_id] if batch_id else [])
    with db() as s:
        return reporting.rows(s, RawRecord, where=where, limit=limit, offset=offset)


class RunRequest(BaseModel):
    as_of: date


@app.post("/runs", status_code=201)
def create_run(body: RunRequest, response: Response, actor: str = Depends(operator), db=Depends(sessions)):
    result = reconcile.run(db, body.as_of, actor=actor, actor_type="HUMAN")
    if result["reused"]:
        response.status_code = 200
    return result


@app.get("/runs")
def list_runs(limit: int = Limit, offset: int = Offset, actor: str = Depends(viewer), db=Depends(sessions)):
    with db() as s:
        found = reporting.rows(s, Run, order=Run.started_at.desc(), limit=limit, offset=offset)
    return [{k: v for k, v in r.items() if k != "rules_snapshot"} for r in found]


@app.get("/runs/{run_id}")
def get_run(run_id: str, actor: str = Depends(viewer), db=Depends(sessions)):
    with db() as s:
        found = reporting.rows(s, Run, where=[Run.id == run_id])
    if not found:
        raise HTTPException(404, "run not found")
    return found[0]


def _filters(date_from: date | None = None, date_to: date | None = None, source: str | None = None,
             currency: Literal["USD", "ZWG", "ZAR"] | None = None, branch: str | None = None,
             status: str | None = None) -> dict:
    return dict(date_from=date_from, date_to=date_to, source=source, currency=currency, branch=branch,
                status=status)


@app.get("/summary")
def get_summary(filters: dict = Depends(_filters), actor: str = Depends(viewer), db=Depends(sessions)):
    with db() as s:
        return reporting.summary(s, **filters)


@app.get("/breakdown/{dimension}")
def get_breakdown(dimension: Literal["source", "channel", "currency", "branch", "business_date", "outcome"],
                  filters: dict = Depends(_filters), actor: str = Depends(viewer), db=Depends(sessions)):
    with db() as s:
        return reporting.breakdown(s, dimension, **filters)


@app.get("/settlements")
def get_settlements(limit: int = Limit, offset: int = Offset, actor: str = Depends(viewer), db=Depends(sessions)):
    with db() as s:
        return reporting.settlements(s, limit, offset)


@app.get("/exceptions")
def list_exceptions(status: str | None = None, category: str | None = None,
                    severity: Literal["LOW", "MEDIUM", "HIGH"] | None = None,
                    currency: Literal["USD", "ZWG", "ZAR"] | None = None,
                    source: str | None = None, branch: str | None = None,
                    business_date: date | None = None, run_id: str | None = None, search: str | None = None,
                    limit: int = Limit, offset: int = Offset, actor: str = Depends(viewer), db=Depends(sessions)):
    where = [column == value for column, value in (
        (ExceptionCase.status, status), (ExceptionCase.category, category),
        (ExceptionCase.severity, severity), (ExceptionCase.currency, currency)) if value]
    with db() as s:
        txn_filters = [c for c, v in ((Transaction.source == source, source), (Transaction.branch == branch, branch),
                                      (Transaction.business_date == business_date, business_date),
                                      (Transaction.source_txn_id == search, search)) if v]
        if run_id:
            txn_filters.append(Transaction.uid.in_(select(Decision.txn_uid).where(Decision.run_id == run_id)))
        if txn_filters:
            linked = text("EXISTS (SELECT 1 FROM json_array_elements_text(exceptions.txn_uids) u "
                          "WHERE u = ANY(:uids))")
            uids = list(s.scalars(select(Transaction.uid).where(*txn_filters)))
            where.append(linked.bindparams(uids=uids))
        return reporting.rows(s, ExceptionCase, where=where, order=ExceptionCase.id, limit=limit, offset=offset)


@app.get("/exceptions/{case_id}")
def investigate(case_id: int, actor: str = Depends(viewer), db=Depends(sessions)):
    with db() as s:
        case = s.get(ExceptionCase, case_id)
        if case is None:
            raise HTTPException(404, "exception not found")
        uids = case.txn_uids
        records = reporting.rows(s, Transaction, where=[Transaction.uid.in_(uids)], limit=200)
        raw = reporting.rows(s, RawRecord, where=[RawRecord.id.in_(uids)], limit=200)
        return {
            "exception": reporting.rows(s, ExceptionCase, where=[ExceptionCase.id == case_id])[0],
            "records": records,
            "raw_records": raw,
            "candidates": reporting.rows(s, Candidate, where=[
                Candidate.core_uid.in_(uids) | Candidate.channel_uid.in_(uids)], limit=200),
            "matches": reporting.rows(s, Match, where=[
                Match.core_uid.in_(uids) | Match.channel_uid.in_(uids)], limit=200),
            "decisions": reporting.rows(s, Decision, where=[Decision.txn_uid.in_(uids)], limit=200),
            "audit": reporting.rows(s, AuditEvent, where=[
                AuditEvent.entity_type == "exception", AuditEvent.entity_id == str(case_id)], limit=200),
        }


class ActionRequest(BaseModel):
    action: Literal["assign", "investigate", "escalate", "resolve", "reopen"]
    note: str = Field("", max_length=4000)
    evidence: str = Field("", max_length=1000)
    assignee: str = Field("", max_length=80)


def _workflow(function):
    try:
        return function()
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except exceptions.WorkflowError as exc:
        raise HTTPException(409, str(exc)) from None


@app.post("/exceptions/{case_id}/actions")
def exception_action(case_id: int, body: ActionRequest, actor: str = Depends(analyst), db=Depends(sessions)):
    def apply():
        with db.begin() as s:
            case = exceptions.act(s, case_id, body.action, actor, note=body.note, evidence=body.evidence,
                                  assignee=body.assignee)
            return {"id": case.id, "status": case.status, "assignee": case.assignee}
    return _workflow(apply)


class UnmatchRequest(BaseModel):
    reason: str = Field(..., min_length=10, max_length=4000)


@app.post("/matches/{match_id}/unmatch")
def unmatch(match_id: int, body: UnmatchRequest, actor: str = Depends(operator), db=Depends(sessions)):
    def apply():
        with db.begin() as s:
            exceptions.unmatch(s, match_id, actor, body.reason)
        return {"id": match_id, "active": False}
    return _workflow(apply)


@app.get("/audit")
def audit_events(entity_type: str | None = None, entity_id: str | None = None, action: str | None = None,
                 limit: int = Limit, offset: int = Offset, actor: str = Depends(viewer), db=Depends(sessions)):
    where = [column == value for column, value in (
        (AuditEvent.entity_type, entity_type), (AuditEvent.entity_id, entity_id),
        (AuditEvent.action, action)) if value]
    with db() as s:
        return reporting.rows(s, AuditEvent, where=where, order=AuditEvent.id.desc(), limit=limit, offset=offset)


@app.get("/reports/{name}.csv")
def report(name: str, actor: str = Depends(viewer), db=Depends(sessions)):
    if name not in reporting.REPORTS:
        raise HTTPException(404, f"report must be one of {reporting.REPORTS}")
    with db() as s:
        content = reporting.report_csv(s, name)
    return Response(content, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
