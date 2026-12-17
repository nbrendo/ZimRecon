"""Idempotent, transactional batch ingestion."""
import csv
import hashlib
import io
import json
import os
import re
import stat
import time
import uuid
from datetime import date, datetime

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from . import audit
from .config import raw_dir
from .db import Batch, FxRate, RawRecord, SettlementStatement, Transaction, now
from .feeds import ALL_SOURCES, FEEDS, SETTLEMENT_SOURCES, expected_header
from .money import parse_amount
from .rules import load_rules
from .validation import BUSINESS_TZ, standardise

MAX_BYTES = 200 * 1024 * 1024


class IngestionError(Exception):
    pass


def _store_raw(content: bytes, checksum: str) -> str:
    """Content-addressed copy of the original file; never overwritten."""
    directory = raw_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{checksum}.csv"
    if not path.exists():
        temp = directory / f".{checksum}.{uuid.uuid4().hex}"
        temp.write_bytes(content)
        os.replace(temp, path)
        path.chmod(stat.S_IREAD)
    elif hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
        raise IngestionError(f"stored raw file {path.name} does not match its checksum")
    return str(path)


def _parse(content: bytes, source: str) -> list[tuple[dict, list[str]]]:
    try:
        reader = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, None)
        expected = expected_header(source)
        if header is None:
            raise IngestionError("file is empty")
        if sorted(header) != sorted(expected):
            missing, extra = set(expected) - set(header), set(header) - set(expected)
            raise IngestionError(f"schema violation: missing={sorted(missing)} unexpected={sorted(extra)}")
        rows = []
        for values in reader:
            payload = dict(zip(header, values))
            if len(values) != len(header):
                payload["_raw_values"] = values
                rows.append((payload, ["malformed_row"]))
            elif any("\x00" in v for v in values):
                raise IngestionError("file contains NUL bytes")
            else:
                rows.append((payload, []))
        return rows
    except (UnicodeDecodeError, csv.Error) as exc:
        raise IngestionError(f"unreadable CSV: {exc}") from exc


def _statement(row: dict) -> tuple[dict | None, list[str]]:
    try:
        currency = row["currency"]
        return {"settlement_ref": row["settlement_ref"], "batch_ref": row["batch_ref"], "currency": currency,
                "gross": parse_amount(row["gross_amount"], currency, signed=True),
                "fee": parse_amount(row["fee_amount"], currency, signed=True),
                "net": parse_amount(row["net_amount"], currency, signed=True),
                "txn_count": int(row["txn_count"]),
                "settlement_date": date.fromisoformat(row["settlement_date"])}, []
    except ValueError as exc:
        return None, [f"invalid_statement:{exc}"]


def _fx(row: dict) -> tuple[dict | None, list[str]]:
    try:
        rate = parse_amount_rate(row["rate"])
        moment = datetime.fromisoformat(row["effective_at"])
        if moment.tzinfo is None or not row["rate_id"]:
            raise ValueError("rate_id and timezone-aware effective_at are required")
        return {**row, "rate": rate, "effective_at": moment}, []
    except ValueError as exc:
        return None, [f"invalid_fx_rate:{exc}"]


def parse_amount_rate(text: str):
    from decimal import Decimal
    if not re.match(r"^[0-9]{1,10}(\.[0-9]{1,10})?$", text) or Decimal(text) <= 0:
        raise ValueError(f"invalid rate {text!r}")
    return Decimal(text)


def _transform(source: str, parsed, engine: str) -> list[tuple[dict | None, list[str]]]:
    good = [payload for payload, errors in parsed if not errors]
    if source in FEEDS:
        if engine == "spark":
            from .spark_engine import standardise_many
            results = iter(standardise_many(source, good))
        else:
            results = (standardise(source, row) for row in good)
    else:
        results = map(_fx if source == "fx" else _statement, good)
    return [(None, errors) if errors else next(results) for _, errors in parsed]


def _summary(batch: Batch, duplicate: bool) -> dict:
    keys = ("id", "source", "file_name", "status", "total_rows", "accepted_rows", "rejected_rows", "is_late",
            "error")
    return {**{k: getattr(batch, k) for k in keys}, "duplicate_file": duplicate}


def ingest(sessions, content: bytes, file_name: str, source: str, *, received_at: datetime | None = None,
           actor: str = "system", actor_type: str = "SYSTEM", engine: str | None = None,
           timings: dict | None = None) -> dict:
    if source not in ALL_SOURCES:
        raise ValueError(f"unknown source {source!r}")
    if len(content) > MAX_BYTES:
        raise ValueError("file too large")
    engine = engine or os.getenv("ZIMRECON_ENGINE", "python")
    file_name = os.path.basename(file_name.replace("\\", "/"))[:255]
    received_at = received_at or now()
    checksum = hashlib.sha256(content).hexdigest()
    who = {"actor": actor, "actor_type": actor_type}

    def existing(session):
        return session.scalar(select(Batch).where(Batch.source == source, Batch.checksum == checksum))

    def duplicate(session, batch):
        audit.record(session, [audit.event("DUPLICATE_FILE", "batch", batch.id,
                                           key=f"dup:{batch.id}:{file_name}", detail={"file": file_name}, **who)])
        return _summary(batch, True)

    with sessions.begin() as session:
        batch = existing(session)
        if batch and batch.status == "COMPLETED":
            return duplicate(session, batch)

    match = re.search(r"_(\d{4})(\d{2})(\d{2})\.csv$", file_name)
    try:
        business_date = date(*map(int, match.groups())) if match else None
    except ValueError:
        business_date = None
    lateness = load_rules()["lateness_days"]
    is_late = bool(business_date) and (received_at.astimezone(BUSINESS_TZ).date() - business_date).days > lateness
    values = {"source": source, "file_name": file_name, "checksum": checksum,
              "stored_path": _store_raw(content, checksum), "business_date": business_date,
              "schema_version": FEEDS[source].schema_version if source in FEEDS else "1",
              "received_at": received_at, "is_late": is_late}

    def upsert(session, status, error=None):
        batch = existing(session)
        if batch is None:
            batch = Batch(id=uuid.uuid4().hex, attempts=1, status=status, **values)
            session.add(batch)
        else:
            batch.attempts += 1
            batch.status = status
        batch.error = error
        session.flush()
        return batch

    try:
        started = time.perf_counter()
        parsed = _parse(content, source)
        results = _transform(source, parsed, engine)
        transformed = time.perf_counter()
        with sessions.begin() as session:
            batch = upsert(session, "COMPLETED")
            raw, canonical = [], []
            for number, ((payload, _), (record, reasons)) in enumerate(zip(parsed, results), start=1):
                uid = hashlib.sha256(f"{source}|{checksum}|{number}".encode()).hexdigest()[:32]
                raw.append({"id": uid, "batch_id": batch.id, "row_number": number, "payload": payload,
                            "row_hash": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
                            "accepted": record is not None, "reasons": reasons})
                if record is None:
                    continue
                if source in FEEDS:
                    canonical.append({"uid": uid, "batch_id": batch.id, "held": False, **record})
                elif source == "fx":
                    canonical.append({**record, "batch_id": batch.id})
                else:
                    canonical.append({"uid": uid, "batch_id": batch.id, "channel": SETTLEMENT_SOURCES[source],
                                      **record})
            model = Transaction if source in FEEDS else FxRate if source == "fx" else SettlementStatement
            if raw:
                session.execute(insert(RawRecord), raw)
            if canonical:
                session.execute(insert(model), canonical)  # a reused rate_id fails the whole batch
            batch.total_rows = len(raw)
            batch.accepted_rows = len(canonical)
            batch.rejected_rows = len(raw) - len(canonical)
            audit.record(session, [audit.event(
                "BATCH_INGESTED", "batch", batch.id, key=f"ingest:{batch.id}",
                detail={"file": file_name, "checksum": checksum, "accepted": batch.accepted_rows,
                        "rejected": batch.rejected_rows, "engine": engine}, **who)])
        if timings is not None:
            timings["transform"] = timings.get("transform", 0) + transformed - started
            timings["write"] = timings.get("write", 0) + time.perf_counter() - transformed
        return _summary(batch, False)
    except Exception as exc:
        # The data transaction has rolled back; record the failure separately.
        message = str(exc) if isinstance(exc, IngestionError) else f"{type(exc).__name__}: {str(exc)[:300]}"
        with sessions.begin() as session:
            batch = existing(session)
            if batch and batch.status == "COMPLETED":  # a concurrent submission won
                return duplicate(session, batch)
            try:
                batch = upsert(session, "FAILED", message)
            except IntegrityError:
                raise IngestionError(message) from exc
            audit.record(session, [audit.event("BATCH_FAILED", "batch", batch.id,
                                               key=f"fail:{batch.id}:{batch.attempts}",
                                               detail={"error": message}, **who)])
        return _summary(batch, False)
