"""Metrics and exports. Every figure is computed from stored rows; currencies are never added together.

Denominator of the reconciliation rate: accepted transaction records, excluding ledger
SETTLEMENT postings (reported under settlements) and NOT_ELIGIBLE (failed) records.
Duplicates, pending and unresolved records stay in the denominator.
"""
import csv
import io
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import String, case, cast, func, select

from .db import (Batch, ExceptionCase, Match, RawRecord, Run, SettlementResult, Transaction)
from .matching import MATCHED

DIMENSIONS = {"source": Transaction.source, "channel": Transaction.channel, "currency": Transaction.currency,
              "branch": Transaction.branch, "business_date": Transaction.business_date,
              "outcome": Transaction.outcome}


def _filtered(query, date_from=None, date_to=None, source=None, currency=None, branch=None, status=None):
    for condition in (
        Transaction.business_date >= date_from if date_from else None,
        Transaction.business_date <= date_to if date_to else None,
        Transaction.source == source if source else None,
        Transaction.currency == currency if currency else None,
        Transaction.branch == branch if branch else None,
        Transaction.outcome == status if status else None,
    ):
        if condition is not None:
            query = query.where(condition)
    return query


def _eligible(query):
    return query.where(Transaction.txn_type != "SETTLEMENT",
                       func.coalesce(Transaction.outcome, "") != "NOT_ELIGIBLE")


def breakdown(session, dimension: str, **filters) -> list[dict]:
    """Counts and per-currency values. Value matched counts both sides separately by source."""
    column = DIMENSIONS[dimension]
    matched = Transaction.outcome.in_(MATCHED)
    query = _eligible(_filtered(select(
        cast(column, String), Transaction.currency, func.count(),
        func.count().filter(matched),
        func.coalesce(func.sum(Transaction.amount).filter(matched), 0),
        func.coalesce(func.sum(Transaction.amount).filter(func.coalesce(matched, False).is_(False)), 0),
    ), **filters)).group_by(column, Transaction.currency).order_by(column, Transaction.currency)
    return [{dimension: key, "currency": ccy, "records": total, "matched": n, "unmatched": total - n,
             "matched_value": str(mv), "unmatched_value": str(uv)}
            for key, ccy, total, n, mv, uv in session.execute(query)]


def summary(session, **filters) -> dict:
    by_source = breakdown(session, "source", **filters)
    total = sum(r["records"] for r in by_source)
    matched = sum(r["matched"] for r in by_source)
    batches = session.execute(select(
        func.count(), func.count().filter(Batch.status == "FAILED"), func.count().filter(Batch.is_late),
        func.coalesce(func.sum(Batch.total_rows), 0), func.coalesce(func.sum(Batch.rejected_rows), 0))).one()
    now = datetime.now(timezone.utc)
    ages = case((ExceptionCase.first_seen > func.now() - func.make_interval(0, 0, 0, 1), "<1d"),
                (ExceptionCase.first_seen > func.now() - func.make_interval(0, 0, 0, 7), "1-7d"), else_=">7d")
    open_cases = session.execute(select(ExceptionCase.severity, ages, func.count())
                                 .where(ExceptionCase.status.not_in(["RESOLVED_WITH_EVIDENCE", "CLOSED_BY_ENGINE"]))
                                 .group_by(ExceptionCase.severity, ages)).all()
    return {
        "generated_at": now.isoformat(),
        "files_received": batches[0], "files_failed": batches[1], "files_late": batches[2],
        "source_rows": batches[3], "rejected_rows": batches[4],
        "eligible_records": total, "matched_records": matched, "unmatched_records": total - matched,
        "reconciliation_rate_pct": str((Decimal(100 * matched) / total).quantize(Decimal("0.01"))) if total else None,
        "by_source_currency": by_source,
        "open_exceptions": [{"severity": s, "age": a, "count": n} for s, a, n in open_cases],
    }


def rows(session, model, *, where=(), order=None, limit: int = 100, offset: int = 0) -> list[dict]:
    query = select(model.__table__).where(*where).order_by(order if order is not None else model.__table__.c[0])
    # Decimals leave as strings: JSON numbers would be read back as binary floats.
    return [{k: str(v) if isinstance(v, Decimal) else v for k, v in r._mapping.items()}
            for r in session.execute(query.limit(limit).offset(offset))]


def settlements(session, limit: int = 10000, offset: int = 0) -> list[dict]:
    newest = select(func.max(SettlementResult.id)).group_by(SettlementResult.batch_ref)
    return rows(session, SettlementResult, where=[SettlementResult.id.in_(newest)],
                order=SettlementResult.batch_ref, limit=limit, offset=offset)


REPORTS = ("exceptions", "matches", "rejected", "settlements", "breakdown", "runs")


def report_csv(session, name: str) -> str:
    """Deterministically ordered CSV. Text cells that could be spreadsheet formulas are quoted with '."""
    big = 1_000_000
    if name == "exceptions":
        data = rows(session, ExceptionCase, limit=big)
    elif name == "matches":
        data = rows(session, Match, limit=big)
    elif name == "rejected":
        query = (select(Batch.source, Batch.file_name, RawRecord.batch_id, RawRecord.row_number,
                        RawRecord.reasons, RawRecord.payload)
                 .join(Batch, Batch.id == RawRecord.batch_id).where(RawRecord.accepted.is_(False))
                 .order_by(Batch.source, Batch.file_name, RawRecord.row_number))
        data = [dict(r._mapping) for r in session.execute(query)]
    elif name == "settlements":
        data = settlements(session)
    elif name == "breakdown":
        data = breakdown(session, "business_date")
    elif name == "runs":
        data = rows(session, Run, order=Run.started_at, limit=big)
        for r in data:
            r.pop("rules_snapshot")
    else:
        raise LookupError(f"unknown report {name!r}")
    out = io.StringIO(newline="")
    if data:
        writer = csv.DictWriter(out, list(data[0]), lineterminator="\n")
        writer.writeheader()
        for row in data:
            writer.writerow({k: ("'" + v if isinstance(v, str) and v[:1] in "=+@\t\r" else v)
                             for k, v in row.items()})
    return out.getvalue()
