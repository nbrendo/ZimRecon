"""PySpark implementation of the standardisation rules for large batches.

Raw values arrive as strings and are only converted with try_* functions, so a bad
row is rejected with reasons instead of failing the job under Spark 4 ANSI mode.
"""
from datetime import timezone
from decimal import Decimal
from functools import lru_cache

from pyspark.sql import Column, SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

from .feeds import CHANNELS, FEEDS
from .validation import AMOUNT_RE, MINOR_RE, REQUIRED, TIME_RE

_SPARK_TIME = {"%Y-%m-%d %H:%M:%S": "yyyy-MM-dd HH:mm:ss", "%d/%m/%Y %H:%M:%S": "dd/MM/yyyy HH:mm:ss",
               "%Y%m%d%H%M%S": "yyyyMMddHHmmss", "iso": "yyyy-MM-dd'T'HH:mm:ssxxx"}
MONEY = T.DecimalType(18, 2)


@lru_cache
def session() -> SparkSession:
    return (SparkSession.builder.master("local[*]").appName("zimrecon")
            .config("spark.sql.session.timeZone", "UTC").config("spark.ui.enabled", "false")
            .config("spark.sql.shuffle.partitions", "8").getOrCreate())


def _lookup(mapping: dict[str, str], column: Column) -> Column:
    pairs = [F.lit(x) for item in mapping.items() for x in item]
    return F.try_element_at(F.create_map(*pairs), column)


def _norm(column: Column) -> Column:
    return F.regexp_replace(F.upper(column), "[^A-Z0-9]", "")


def standardise_many(source: str, rows: list[dict[str, str]]) -> list[tuple[dict | None, list[str]]]:
    if not rows:
        return []
    feed = FEEDS[source]
    names = list(feed.columns)
    schema = T.StructType([T.StructField("_i", T.IntegerType())] + [T.StructField(n, T.StringType()) for n in names])
    data = [(i, *((row.get(feed.columns[n]) or "").strip() for n in names)) for i, row in enumerate(rows)]
    df = session().createDataFrame(data, schema)
    v = {n: F.col(n) for n in names}

    txn_type = _lookup(feed.types, v["txn_type"])
    status = _lookup(feed.statuses, v["status"])
    currency = _lookup(feed.currencies, v["currency"])
    pattern = MINOR_RE if feed.minor_units else AMOUNT_RE
    number = F.when(v["amount"].rlike(pattern), v["amount"].try_cast(T.DecimalType(24, 8)))
    if feed.minor_units:
        number = number / F.lit(Decimal(100))
    amount = number.try_cast(MONEY)

    shaped = v["time"].rlike(TIME_RE[feed.time_format])
    if feed.time_format == "epoch":
        moment = F.when(shaped, F.timestamp_seconds(v["time"].try_cast("long")))
    else:
        parsed = F.try_to_timestamp(v["time"], F.lit(_SPARK_TIME[feed.time_format]))
        if feed.time_format != "iso":  # parsed as UTC; shift by the feed's fixed offset
            parsed = parsed - F.make_interval(hours=F.lit(feed.utc_offset_hours))
        moment = F.when(shaped, parsed)

    if source == "core":
        channel = v["channel"]
        direction = _lookup({"D": "DEBIT", "C": "CREDIT"}, v["direction"])
    else:
        channel = F.lit(source)
        direction = F.when(txn_type.isin("REFUND", "REVERSAL"), "CREDIT").otherwise("DEBIT")

    def flag(condition: Column, reason: str) -> Column:
        return F.when(condition, F.lit(reason))

    def present(n: str) -> Column:
        return v[n] != ""

    checks = [flag(v[n] == "", f"missing:{n}") for n in REQUIRED]
    checks += [
        flag(present("txn_type") & txn_type.isNull(), "unknown_txn_type"),
        flag(present("status") & status.isNull(), "unknown_status"),
        flag(present("currency") & currency.isNull(), "unknown_currency"),
        flag(present("amount") & (amount.isNull() | (amount <= 0)), "invalid_amount"),
        flag(present("time") & moment.isNull(), "invalid_time"),
    ]
    if source == "core":
        checks += [flag(~channel.isin(*CHANNELS), "unknown_channel"),
                   flag(direction.isNull(), "invalid_direction")]

    def optional(n: str) -> Column:
        return v[n] if n in v else F.lit("")

    result = df.select(
        "_i", F.array_compact(F.array(*checks)).alias("reasons"),
        v["source_txn_id"].alias("source_txn_id"), v["reference"].alias("reference"),
        _norm(v["reference"]).alias("norm_ref"), channel.alias("channel"), txn_type.alias("txn_type"),
        direction.alias("direction"), status.alias("status"), currency.alias("currency"), amount.alias("amount"),
        F.unix_timestamp(moment).alias("epoch"),
        F.to_date(moment + F.expr("INTERVAL 2 HOURS")).alias("business_date"),
        _norm(v["account"]).alias("account_ref"), optional("branch").alias("branch"),
        optional("merchant").alias("merchant"), _norm(optional("original_reference")).alias("original_ref"),
        optional("settlement_batch").alias("settlement_batch"),
    )
    from datetime import datetime

    out: list = [None] * len(rows)
    for r in result.toLocalIterator():
        record = r.asDict()
        index, reasons = record.pop("_i"), list(record.pop("reasons"))
        if reasons:
            out[index] = (None, reasons)
            continue
        record["txn_time"] = datetime.fromtimestamp(record.pop("epoch"), timezone.utc)
        out[index] = ({"source": source, **record}, [])
    return out
