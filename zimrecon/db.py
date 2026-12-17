"""PostgreSQL schema (authoritative operational store)."""
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import lru_cache

from sqlalchemy import (JSON, Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint, create_engine, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import database_url

Money = Numeric(18, 2)


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), date: Date, dict: JSON, list: JSON}


class Batch(Base):
    __tablename__ = "batches"
    __table_args__ = (UniqueConstraint("source", "checksum"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source: Mapped[str] = mapped_column(String(40))
    file_name: Mapped[str] = mapped_column(String(255))
    checksum: Mapped[str] = mapped_column(String(64))
    stored_path: Mapped[str] = mapped_column(Text)
    schema_version: Mapped[str] = mapped_column(String(10))
    business_date: Mapped[date | None]
    received_at: Mapped[datetime]
    is_late: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(12))  # COMPLETED | FAILED
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    accepted_rows: Mapped[int] = mapped_column(Integer, default=0)
    rejected_rows: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    error: Mapped[str | None] = mapped_column(Text)


class RawRecord(Base):
    """Immutable evidence: a database trigger blocks UPDATE and DELETE."""
    __tablename__ = "raw_records"
    __table_args__ = (UniqueConstraint("batch_id", "row_number"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("batches.id"))
    row_number: Mapped[int]
    row_hash: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict]
    accepted: Mapped[bool] = mapped_column(Boolean, index=True)
    reasons: Mapped[list]


class Transaction(Base):
    __tablename__ = "transactions"
    uid: Mapped[str] = mapped_column(ForeignKey("raw_records.id"), primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("batches.id"), index=True)
    source: Mapped[str] = mapped_column(String(20), index=True)
    source_txn_id: Mapped[str] = mapped_column(String(64), index=True)
    reference: Mapped[str] = mapped_column(String(128))
    norm_ref: Mapped[str] = mapped_column(String(128), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    txn_type: Mapped[str] = mapped_column(String(12))
    direction: Mapped[str] = mapped_column(String(6))
    status: Mapped[str] = mapped_column(String(8))
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(Money)
    txn_time: Mapped[datetime]
    business_date: Mapped[date] = mapped_column(index=True)
    account_ref: Mapped[str] = mapped_column(String(40))
    branch: Mapped[str] = mapped_column(String(20))
    merchant: Mapped[str] = mapped_column(String(200))
    original_ref: Mapped[str] = mapped_column(String(128))
    settlement_batch: Mapped[str] = mapped_column(String(64), index=True)
    # Projection of the decision history below.
    outcome: Mapped[str | None] = mapped_column(String(24), index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    counterpart_uid: Mapped[str | None] = mapped_column(String(32))
    held: Mapped[bool] = mapped_column(Boolean, default=False)  # human unmatch: engine must not re-match


class FxRate(Base):
    __tablename__ = "fx_rates"
    rate_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    base_currency: Mapped[str] = mapped_column(String(3))
    quote_currency: Mapped[str] = mapped_column(String(3))
    rate: Mapped[Decimal] = mapped_column(Numeric(20, 10))
    effective_at: Mapped[datetime]
    rate_source: Mapped[str] = mapped_column(String(40))
    batch_id: Mapped[str] = mapped_column(ForeignKey("batches.id"))


class SettlementStatement(Base):
    __tablename__ = "settlement_statements"
    uid: Mapped[str] = mapped_column(ForeignKey("raw_records.id"), primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("batches.id"))
    channel: Mapped[str] = mapped_column(String(20))
    settlement_ref: Mapped[str] = mapped_column(String(80))
    batch_ref: Mapped[str] = mapped_column(String(64), index=True)
    currency: Mapped[str] = mapped_column(String(3))
    gross: Mapped[Decimal] = mapped_column(Money)
    fee: Mapped[Decimal] = mapped_column(Money)
    net: Mapped[Decimal] = mapped_column(Money)
    txn_count: Mapped[int]
    settlement_date: Mapped[date]


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    as_of: Mapped[date]
    rules_version: Mapped[str] = mapped_column(String(20))
    rules_hash: Mapped[str] = mapped_column(String(64))
    rules_snapshot: Mapped[dict]
    actor: Mapped[str] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(default=now)
    finished_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(12))
    summary: Mapped[dict]


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), index=True)
    txn_uid: Mapped[str] = mapped_column(ForeignKey("transactions.uid"), index=True)
    outcome: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(Text)
    counterpart_uid: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(default=now)


class Match(Base):
    __tablename__ = "matches"
    # One active match per record: enforced by the database, not only by code.
    __table_args__ = (
        Index("uq_match_core", "core_uid", unique=True, postgresql_where=text("active")),
        Index("uq_match_channel", "channel_uid", unique=True, postgresql_where=text("active")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"))
    core_uid: Mapped[str] = mapped_column(ForeignKey("transactions.uid"))
    channel_uid: Mapped[str] = mapped_column(ForeignKey("transactions.uid"))
    method: Mapped[str] = mapped_column(String(16))
    rule_id: Mapped[str] = mapped_column(String(40))
    score: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    evidence: Mapped[dict]
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(default=now)


class Candidate(Base):
    __tablename__ = "candidates"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    core_uid: Mapped[str] = mapped_column(ForeignKey("transactions.uid"), index=True)
    channel_uid: Mapped[str] = mapped_column(ForeignKey("transactions.uid"), index=True)
    score: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    signals: Mapped[dict]
    decision: Mapped[str] = mapped_column(String(8))  # AUTO | REVIEW


class SettlementResult(Base):
    """Append-only history; the newest row per batch_ref is current."""
    __tablename__ = "settlement_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"))
    batch_ref: Mapped[str] = mapped_column(String(64), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(Text)
    gross: Mapped[Decimal] = mapped_column(Money)
    fee: Mapped[Decimal] = mapped_column(Money)
    net: Mapped[Decimal] = mapped_column(Money)
    posted: Mapped[Decimal] = mapped_column(Money)
    evidence: Mapped[dict]


class ExceptionCase(Base):
    __tablename__ = "exceptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    category: Mapped[str] = mapped_column(String(24), index=True)
    severity: Mapped[str] = mapped_column(String(8), index=True)
    status: Mapped[str] = mapped_column(String(24), index=True, default="OPEN")
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(Money)
    counterpart_amount: Mapped[Decimal | None] = mapped_column(Money)
    txn_uids: Mapped[list]
    batch_ids: Mapped[list]
    rules_version: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict]
    assignee: Mapped[str | None] = mapped_column(String(80))
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    first_seen: Mapped[datetime] = mapped_column(default=now)
    last_updated: Mapped[datetime] = mapped_column(default=now)


class AuditEvent(Base):
    """Append-only: a database trigger blocks UPDATE and DELETE."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_key: Mapped[str] = mapped_column(String(200), unique=True)
    ts: Mapped[datetime] = mapped_column(default=now, index=True)
    actor: Mapped[str] = mapped_column(String(80))
    actor_type: Mapped[str] = mapped_column(String(6))  # SYSTEM | HUMAN
    action: Mapped[str] = mapped_column(String(40), index=True)
    entity_type: Mapped[str] = mapped_column(String(20))
    entity_id: Mapped[str] = mapped_column(String(80), index=True)
    detail: Mapped[dict]


APPEND_ONLY = ("audit_events", "raw_records")


@lru_cache
def engine(url: str | None = None):
    return create_engine(url or database_url(), pool_pre_ping=True)


def session_factory(url: str | None = None):
    return sessionmaker(engine(url), expire_on_commit=False)
