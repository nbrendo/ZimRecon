"""Row validation and standardisation (reference implementation).

spark_engine.py implements the same rules as Spark column expressions;
tests/test_spark_parity.py asserts that the two produce identical results.
"""
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .feeds import CHANNELS, FEEDS, Feed

BUSINESS_TZ = timezone(timedelta(hours=2))  # Africa/Harare has no daylight saving
AMOUNT_RE = r"^[0-9]{1,14}(\.[0-9]{1,2}0*)?$"
MINOR_RE = r"^[0-9]{1,15}$"
TIME_RE = {
    "iso": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$",
    "epoch": r"^\d{9,10}$",
    "%Y-%m-%d %H:%M:%S": r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$",
    "%d/%m/%Y %H:%M:%S": r"^\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}$",
    "%Y%m%d%H%M%S": r"^\d{14}$",
}
REQUIRED = ("source_txn_id", "txn_type", "amount", "currency", "time", "account", "status")


def normalise_ref(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def parse_time(feed: Feed, text: str) -> datetime | None:
    if not re.match(TIME_RE[feed.time_format], text, re.ASCII):
        return None
    try:
        if feed.time_format == "epoch":
            return datetime.fromtimestamp(int(text), timezone.utc)
        if feed.time_format == "iso":
            return datetime.fromisoformat(text).astimezone(timezone.utc)
        naive = datetime.strptime(text, feed.time_format)
    except (ValueError, OverflowError):
        return None
    return naive.replace(tzinfo=timezone(timedelta(hours=feed.utc_offset_hours))).astimezone(timezone.utc)


def standardise(source: str, row: dict[str, str]) -> tuple[dict | None, list[str]]:
    """Return (canonical record, []) or (None, reasons). Never drops a row."""
    feed = FEEDS[source]
    v = {name: (row.get(column) or "").strip() for name, column in feed.columns.items()}
    reasons = [f"missing:{name}" for name in REQUIRED if not v[name]]

    txn_type = feed.types.get(v["txn_type"])
    if v["txn_type"] and txn_type is None:
        reasons.append("unknown_txn_type")
    status = feed.statuses.get(v["status"])
    if v["status"] and status is None:
        reasons.append("unknown_status")
    currency = feed.currencies.get(v["currency"])
    if v["currency"] and currency is None:
        reasons.append("unknown_currency")

    amount = None
    if v["amount"]:
        if re.match(MINOR_RE if feed.minor_units else AMOUNT_RE, v["amount"]):
            amount = Decimal(v["amount"]).scaleb(-2) if feed.minor_units else Decimal(v["amount"])
        if amount is None or amount <= 0:
            reasons.append("invalid_amount")
    moment = parse_time(feed, v["time"]) if v["time"] else None
    if v["time"] and moment is None:
        reasons.append("invalid_time")

    if source == "core":
        channel = v["channel"]
        if channel not in CHANNELS:
            reasons.append("unknown_channel")
        direction = {"D": "DEBIT", "C": "CREDIT"}.get(v["direction"])
        if direction is None:
            reasons.append("invalid_direction")
    else:
        channel = source
        direction = "CREDIT" if txn_type in ("REFUND", "REVERSAL") else "DEBIT"

    if reasons:
        return None, reasons
    return {
        "source": source,
        "source_txn_id": v["source_txn_id"],
        "reference": v["reference"],
        "norm_ref": normalise_ref(v["reference"]),
        "channel": channel,
        "txn_type": txn_type,
        "direction": direction,
        "status": status,
        "currency": currency,
        "amount": amount.quantize(Decimal("0.01")),
        "txn_time": moment,
        "business_date": moment.astimezone(BUSINESS_TZ).date(),
        "account_ref": normalise_ref(v["account"]),
        "branch": v.get("branch", ""),
        "merchant": v.get("merchant", ""),
        "original_ref": normalise_ref(v.get("original_reference", "")),
        "settlement_batch": v.get("settlement_batch", ""),
    }, []
