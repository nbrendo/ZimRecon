"""Seeded synthetic data with labelled ground truth. All identities are fictional."""
import csv
import json
import random
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from faker import Faker

from .feeds import FEEDS, FX_COLUMNS, SETTLEMENT_COLUMNS
from .money import round_money
from .rules import load_rules

CAT = timezone(timedelta(hours=2))

DEFAULTS = {
    "seed": 42,
    "events": 2000,
    "start_date": "2026-11-01",
    "days": 7,
    "channel_weights": {"zipit": 30, "zimswitch": 25, "card": 25, "mobile_money": 20},
    "currency_weights": {"USD": 60, "ZWG": 30, "ZAR": 10},
    "branches": 8,
    "customers": 500,
    "merchants": 100,
    "failure_rate": 0.02,
    "late_file_rate": 0.08,
    "anomaly_rates": {
        "missing_in_core": 0.01, "missing_in_channel": 0.01, "amount_mismatch": 0.008,
        "currency_mismatch": 0.004, "duplicate_channel": 0.008, "duplicate_core": 0.004,
        "reference_typo": 0.015, "reference_missing": 0.006, "ambiguous_pair": 0.003,
        "reference_conflict": 0.003, "status_conflict": 0.004, "timestamp_offset": 0.02,
        "large_offset": 0.004, "reversal": 0.01, "reversal_missing_core": 0.003, "refund": 0.01,
        "fx_valid": 0.01, "fx_amount_off": 0.003, "corrupted_row": 0.004,
    },
    "settlement_anomaly_rate": 0.1,
}


def _write(path: Path, header: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, header, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _ref(rng: random.Random) -> str:
    return "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=12))


def format_time(feed, moment: datetime) -> str:
    local = moment.astimezone(timezone(timedelta(hours=feed.utc_offset_hours)))
    if feed.time_format == "epoch":
        return str(int(moment.timestamp()))
    if feed.time_format == "iso":
        return local.isoformat()
    return local.strftime(feed.time_format)


def _row(source: str, **values) -> dict:
    """Encode canonical values into one source system's columns and codes."""
    feed = FEEDS[source]
    reverse = lambda mapping, v: next(k for k, val in mapping.items() if val == v)
    out = {}
    for name, column in feed.columns.items():
        value = values.get(name, "")
        if name == "txn_type":
            value = reverse(feed.types, value)
        elif name == "direction":
            value = value[:1]  # the core ledger encodes D / C
        elif name == "status":
            value = reverse(feed.statuses, value)
        elif name == "currency":
            value = reverse(feed.currencies, value)
        elif name == "amount":
            value = str(int(value * 100)) if feed.minor_units else str(value)
        elif name == "time":
            value = format_time(feed, value)
        out[column] = value
    return out


def generate(out_dir: str | Path, **overrides) -> dict:
    cfg = {**DEFAULTS, **{k: v for k, v in overrides.items() if v is not None}}
    cfg["anomaly_rates"] = {**DEFAULTS["anomaly_rates"], **overrides.get("anomaly_rates", {})}
    rules = load_rules()
    rng = random.Random(cfg["seed"])
    fake = Faker()
    fake.seed_instance(cfg["seed"])
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    branches = [f"BR{i:03d}" for i in range(1, cfg["branches"] + 1)]
    accounts = [f"ZRACC{i:07d}" for i in range(1, cfg["customers"] + 1)]
    merchants = [f"{fake.company()} (fictional)" for _ in range(cfg["merchants"])]
    start = date.fromisoformat(cfg["start_date"])

    # Synthetic test rates only; one USD/ZWG rate per day, effective 00:00 local.
    rates, fx_rows = {}, []
    for offset in range(cfg["days"] + 1):
        day = start + timedelta(days=offset)
        rate = Decimal(25 * 10000 + rng.randint(0, 20000)).scaleb(-4)
        rates[day] = rate
        fx_rows.append({"rate_id": f"FX-TEST-{day:%Y%m%d}", "base_currency": "USD", "quote_currency": "ZWG",
                        "rate": str(rate), "effective_at": datetime.combine(day, time(0), CAT).isoformat(),
                        "rate_source": "SYNTHETIC_TEST"})

    files: dict[tuple[str, date], list[dict]] = defaultdict(list)
    batches: dict[tuple[str, str, date], list[Decimal]] = defaultdict(list)
    truth: list[dict] = []
    short_batches: set[str] = set()  # batches with a row that validation must reject
    counter = defaultdict(int)

    def next_id(source: str) -> str:
        counter[source] += 1
        return f"{source[:3].upper()}-{counter[source]:09d}"

    def put(source: str, moment: datetime, **values) -> tuple[str, str]:
        values.setdefault("source_txn_id", next_id(source))
        files[source, moment.astimezone(CAT).date()].append(_row(source, time=moment, **values))
        return source, values["source_txn_id"]

    labels, weights = zip(*cfg["anomaly_rates"].items())
    weights = list(weights) + [max(0.0, 1 - sum(weights))]
    labels = list(labels) + ["clean"]
    channels = list(cfg["channel_weights"])

    for number in range(1, cfg["events"] + 1):
        label = rng.choices(labels, weights)[0]
        channel = rng.choices(channels, list(cfg["channel_weights"].values()))[0]
        if label.startswith("fx_"):
            channel = "card"
        currency = rng.choices(list(cfg["currency_weights"]), list(cfg["currency_weights"].values()))[0]
        if label.startswith("fx_"):
            currency = "USD"
        day = start + timedelta(days=rng.randrange(cfg["days"]))
        # Keep away from midnight so a clock offset does not cross a business date.
        moment = datetime.combine(day, time(1), CAT) + timedelta(seconds=rng.randrange(22 * 3600))
        amount = Decimal(rng.randint(100, 500_000)).scaleb(-2)
        account, branch = rng.choice(accounts), rng.choice(branches)
        types = [t for t in FEEDS[channel].types.values() if t not in ("REVERSAL", "REFUND")]
        txn_type = rng.choice(types)
        if label == "refund":
            if channel not in ("card", "zimswitch"):
                channel = "card"
            txn_type = "PURCHASE"
        ref = _ref(rng)
        status = "FAILED" if label == "clean" and rng.random() < cfg["failure_rate"] else "SUCCESS"
        if status == "FAILED":
            label = "failed_both"

        event = {"event_id": f"EV{number:08d}", "label": label, "channel": channel, "records": [],
                 "pairs": []}
        truth.append(event)

        def legs(kind, ref, moment, amount, original="", label=label):
            """Emit the channel and ledger records of one economic movement."""
            direction = "CREDIT" if kind in ("REFUND", "REVERSAL") else "DEBIT"
            batch = ""
            if channel in ("card", "mobile_money") and status == "SUCCESS":
                prefix = "CARD" if channel == "card" else "MM"
                batch = f"STL-{prefix}-{currency}-{moment.astimezone(CAT):%Y%m%d}"
            ch = dict(reference=ref, txn_type=kind, amount=amount, currency=currency, account=account,
                      branch=branch, status=status, original_reference=original, settlement_batch=batch,
                      merchant=rng.choice(merchants))
            core = dict(ch, channel=channel, direction=direction, settlement_batch="", merchant="")
            core_time = moment + timedelta(seconds=rng.randint(0, 45))
            if label == "status_conflict":
                ch["status"] = "FAILED"
                ch["settlement_batch"] = batch = ""
            if label == "timestamp_offset":
                core_time = moment + timedelta(seconds=rng.randint(120, 600))
            if label == "large_offset":
                core_time = moment + timedelta(seconds=rng.randint(1000, 1700))
            if label == "reference_typo":
                pos = rng.randrange(12)
                core["reference"] = ref[:pos] + ("7" if ref[pos] != "7" else "8") + ref[pos + 1:]
            elif label in ("reference_missing", "ambiguous_pair"):
                core["reference"] = ""
            if label == "amount_mismatch":
                core["amount"] = amount + Decimal(rng.randint(1, 5000)).scaleb(-2)
            if label == "currency_mismatch":
                core["currency"] = "ZAR" if currency != "ZAR" else "USD"
            if label.startswith("fx_"):
                core["currency"] = "ZWG"
                core["amount"] = round_money(amount * rates[moment.astimezone(CAT).date()], "ZWG")
                if label == "fx_amount_off":
                    core["amount"] += Decimal("15.00")
            made = {}
            missing_channel = label == "missing_in_channel"
            missing_core = label == "missing_in_core" or (label == "reversal_missing_core" and kind == "REVERSAL")
            if not missing_channel:
                if label == "corrupted_row":
                    made["channel"] = put(channel, moment, **{**ch, "amount": Decimal("1.00")})
                    short_batches.add(batch)
                    column = FEEDS[channel].columns["amount"]
                    files[channel, moment.astimezone(CAT).date()][-1][column] = "#CORRUPT"
                else:
                    made["channel"] = put(channel, moment, **ch)
                if batch:
                    sign = -1 if direction == "CREDIT" else 1
                    batches[channel, currency, moment.astimezone(CAT).date()].append(sign * amount)
            if not missing_core:
                made["core"] = put("core", core_time, **core)
            if label == "duplicate_channel" and "channel" in made:
                files[channel, moment.astimezone(CAT).date()].append(
                    dict(files[channel, moment.astimezone(CAT).date()][-1]))
            if label == "duplicate_core" and "core" in made:
                key = ("core", core_time.astimezone(CAT).date())
                files[key].append(dict(files[key][-1]))
            if label == "reference_conflict" and "core" in made:
                event["records"].append(list(put("core", core_time, **{**core, "amount": amount + 100})))
            event["records"].extend(list(v) for v in made.values())
            if len(made) == 2:
                event["pairs"].append([made["core"][1], made["channel"][1]])

        legs(txn_type, ref, moment, amount)
        if label == "ambiguous_pair":
            legs(txn_type, _ref(rng), moment + timedelta(seconds=rng.randint(30, 90)), amount)
        if label in ("reversal", "reversal_missing_core", "refund"):
            kind = "REFUND" if label == "refund" else "REVERSAL"
            legs(kind, _ref(rng), moment + timedelta(seconds=rng.randint(60, 1800)), amount, original=ref)

    # Settlement statements (channel side) and ledger postings (bank side).
    settlements = []
    for (channel, currency, day), amounts in sorted(batches.items()):
        fee_rate = Decimal(rules["settlement"][channel]["fee_rate"])
        gross = sum(amounts, Decimal(0))
        fee = sum((round_money(a * fee_rate, currency) for a in amounts), Decimal(0))
        net = gross - fee
        if net <= 0:
            continue
        prefix = "CARD" if channel == "card" else "MM"
        batch_ref = f"STL-{prefix}-{currency}-{day:%Y%m%d}"
        anomaly = "row_rejected" if batch_ref in short_batches else "clean"
        if anomaly == "clean" and rng.random() < cfg["settlement_anomaly_rate"]:
            anomaly = rng.choice(["fee_error", "partial_posting", "split_posting"])
        stated_fee = fee + Decimal("2.50") if anomaly == "fee_error" else fee
        settle_day = day + timedelta(days=1)
        settlements.append({"batch_ref": batch_ref, "label": anomaly, "channel": channel})
        files[f"{channel}_settlement", settle_day].append(dict(zip(SETTLEMENT_COLUMNS, [
            f"SS-{batch_ref}", batch_ref, currency, str(gross), str(stated_fee), str(gross - stated_fee),
            str(len(amounts)), settle_day.isoformat()])))
        posted = gross - stated_fee
        parts = [posted]
        half = round_money(posted / 2, currency)
        if anomaly == "partial_posting":
            parts = [half]
        elif anomaly == "split_posting":
            parts = [half, posted - half]
        for part in parts:
            put("core", datetime.combine(settle_day, time(9), CAT), reference=f"{batch_ref}-{counter['core']}",
                channel=channel, txn_type="SETTLEMENT", direction="CREDIT", amount=part, currency=currency,
                account="ZRSETTLE001", branch="BR001", status="SUCCESS", settlement_batch=batch_ref)

    manifest = [{"file": "fx_rates.csv", "source": "fx", "business_date": start.isoformat(),
                 "received_at": datetime.combine(start, time(0, 5), CAT).isoformat()}]
    _write(out / "fx_rates.csv", FX_COLUMNS, fx_rows)
    total = len(fx_rows)
    late_count = max(1, round(cfg["late_file_rate"] * len(files))) if cfg["late_file_rate"] > 0 else 0
    late = set(rng.sample(sorted(files), late_count))
    for (source, day), rows in sorted(files.items()):
        name = f"{source}_{day:%Y%m%d}.csv"
        rng.shuffle(rows)
        _write(out / name, FEEDS[source].header if source in FEEDS else SETTLEMENT_COLUMNS, rows)
        total += len(rows)
        lag = 5 if (source, day) in late else 1
        manifest.append({"file": name, "source": source, "business_date": day.isoformat(),
                         "received_at": datetime.combine(day + timedelta(days=lag), time(6), CAT).isoformat()})
    manifest.sort(key=lambda m: (m["received_at"], m["file"]))
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8", newline="\n")
    (out / "ground_truth.json").write_text(
        json.dumps({"config": cfg, "events": truth, "settlements": settlements}), encoding="utf-8", newline="\n")
    return {"events": len(truth), "records": total, "files": len(manifest)}
