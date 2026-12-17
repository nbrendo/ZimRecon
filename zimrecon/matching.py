"""Deterministic, order-independent, explainable matching. Pure functions, no I/O."""
import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from difflib import SequenceMatcher

from .money import round_money

MATCHED = ("MATCHED_EXACT", "MATCHED_FUZZY")
OUTCOMES = MATCHED + ("PENDING_COUNTERPART", "AMOUNT_MISMATCH", "CURRENCY_MISMATCH", "DUPLICATE_SUSPECTED",
                      "REFERENCE_CONFLICT", "REVERSAL_PENDING", "MANUAL_REVIEW", "NOT_ELIGIBLE")


def transition_allowed(old: str | None, new: str) -> bool:
    """The engine never undoes a match; only a human unmatch may (to MANUAL_REVIEW)."""
    return new in OUTCOMES and (old not in MATCHED or old == new)


@dataclass(frozen=True)
class Txn:
    uid: str
    source: str
    source_txn_id: str
    norm_ref: str
    channel: str
    txn_type: str
    direction: str
    status: str
    currency: str
    amount: Decimal
    txn_time: datetime
    account_ref: str


@dataclass
class Decision:
    uid: str
    outcome: str
    reason: str
    counterpart: str | None = None
    group: tuple[str, ...] = ()  # records that share one exception


@dataclass
class Pair:
    core: str
    channel: str
    method: str
    rule_id: str
    score: Decimal
    evidence: dict


@dataclass
class Result:
    decisions: dict[str, Decision] = field(default_factory=dict)
    matches: list[Pair] = field(default_factory=list)
    candidates: list[dict] = field(default_factory=list)

    def decide(self, txns, outcome: str, reason: str) -> None:
        group = tuple(sorted(t.uid for t in txns))
        for t in txns:
            other = next((o.uid for o in txns if o.uid != t.uid), None)
            self.decisions[t.uid] = Decision(t.uid, outcome, reason, other, group)

    def pair(self, core: Txn, channel: Txn, method: str, rule_id: str, score: Decimal, evidence: dict) -> None:
        outcome = "MATCHED_FUZZY" if method == "FUZZY" else "MATCHED_EXACT"
        self.decide([core, channel], outcome, rule_id)
        self.matches.append(Pair(core.uid, channel.uid, method, rule_id, score, evidence))


def _seconds(a: Txn, b: Txn) -> int:
    return abs(int((a.txn_time - b.txn_time).total_seconds()))


def _fx(core: Txn, channel: Txn, rules: dict, rates: list[dict]) -> tuple[str, str, dict] | None:
    """Apply a documented cross-currency rule, or return None if none exists."""
    rule = next((r for r in rules.get("fx", []) if r["channel"] == channel.channel
                 and r["channel_currency"] == channel.currency and r["ledger_currency"] == core.currency), None)
    if rule is None:
        return None
    usable = [r for r in rates if r["base_currency"] == channel.currency and r["quote_currency"] == core.currency
              and r["rate_source"] == rule["rate_source"] and r["effective_at"] <= channel.txn_time]
    if not usable:
        return "MANUAL_REVIEW", "FX_RATE_MISSING", {}
    latest = max(r["effective_at"] for r in usable)
    current = sorted((r for r in usable if r["effective_at"] == latest), key=lambda r: r["rate_id"])
    if len({r["rate"] for r in current}) > 1:
        return "MANUAL_REVIEW", "FX_RATE_INCONSISTENT", {}
    if channel.txn_time - latest > timedelta(hours=rule["max_rate_age_hours"]):
        return "MANUAL_REVIEW", "FX_RATE_STALE", {}
    expected = round_money(channel.amount * current[0]["rate"], core.currency)
    difference = core.amount - expected
    evidence = {"rate_id": current[0]["rate_id"], "rate": str(current[0]["rate"]), "expected": str(expected),
                "fx_difference": str(difference), "tolerance": rule["tolerance"]}
    if abs(difference) > Decimal(rule["tolerance"]):
        return "AMOUNT_MISMATCH", "FX_DIFFERENCE_EXCEEDS_TOLERANCE", evidence
    return "MATCH", rule["id"], evidence


def _exact_pair(result: Result, core: Txn, channel: Txn, rules: dict, rates: list[dict]) -> None:
    both = [core, channel]
    delta = _seconds(core, channel)
    evidence = {"reference": core.norm_ref, "seconds_apart": delta}
    if (core.txn_type, core.direction) != (channel.txn_type, channel.direction):
        return result.decide(both, "REFERENCE_CONFLICT", "TYPE_OR_DIRECTION_DIFFERS")
    if core.status == channel.status == "FAILED":
        return result.decide(both, "NOT_ELIGIBLE", "FAILED_IN_BOTH_SYSTEMS")
    if core.status != "SUCCESS" or channel.status != "SUCCESS":
        return result.decide(both, "MANUAL_REVIEW", f"STATUS_CONFLICT:{core.status}/{channel.status}")
    rule_id = "EXACT_REF"
    if core.currency != channel.currency:
        fx = _fx(core, channel, rules, rates)
        if fx is None:
            return result.decide(both, "CURRENCY_MISMATCH", f"{core.currency}/{channel.currency}")
        outcome, rule_id, fx_evidence = fx
        if outcome != "MATCH":
            return result.decide(both, outcome, rule_id)
        evidence.update(fx_evidence)
    elif core.amount != channel.amount:
        return result.decide(both, "AMOUNT_MISMATCH", f"{core.amount - channel.amount} {core.currency}")
    if delta > rules["matching"]["exact_window_seconds"]:
        return result.decide(both, "MANUAL_REVIEW", "OUTSIDE_TIME_WINDOW")
    result.pair(core, channel, "EXACT", rule_id, Decimal("1.0000"), evidence)


def score(core: Txn, channel: Txn, config: dict) -> tuple[Decimal, dict]:
    window = config["fuzzy_window_seconds"]
    similarity = (Decimal(str(round(SequenceMatcher(None, core.norm_ref, channel.norm_ref, autojunk=False).ratio(), 4)))
                  if core.norm_ref and channel.norm_ref else Decimal(0))
    signals = {"reference": similarity, "account": Decimal(int(core.account_ref == channel.account_ref)),
               "time": Decimal(1) - Decimal(_seconds(core, channel)) / Decimal(window)}
    total = sum(Decimal(config["weights"][k]) * v for k, v in signals.items())
    q = Decimal("0.0001")
    return total.quantize(q, ROUND_HALF_EVEN), {k: str(v.quantize(q, ROUND_HALF_EVEN)) for k, v in signals.items()}


def _fuzzy(result: Result, pool: list[Txn], rules: dict) -> None:
    """Score every plausible pair first, then decide. No greedy consumption."""
    config = rules["matching"]
    window = config["fuzzy_window_seconds"]
    auto, review = Decimal(config["auto_threshold"]), Decimal(config["review_threshold"])
    margin = Decimal(config["ambiguity_margin"])
    blocks: dict[tuple, tuple[list, list]] = defaultdict(lambda: ([], []))
    for t in pool:
        blocks[t.channel, t.currency, t.txn_type, t.direction, t.amount][t.source != "core"].append(t)

    edges: dict[tuple[str, str], tuple[Decimal, dict]] = {}
    by_uid = {t.uid: t for t in pool}
    near: dict[str, list[tuple[Decimal, str]]] = defaultdict(list)
    for cores, channels in blocks.values():
        channels.sort(key=lambda t: (t.txn_time, t.uid))
        start = 0
        for core in sorted(cores, key=lambda t: (t.txn_time, t.uid)):
            while start < len(channels) and (core.txn_time - channels[start].txn_time).total_seconds() > window:
                start += 1
            for channel in channels[start:]:
                if (channel.txn_time - core.txn_time).total_seconds() > window:
                    break
                total, signals = score(core, channel, config)
                if total >= review:
                    edges[core.uid, channel.uid] = (total, signals)
                    near[core.uid].append((total, channel.uid))
                    near[channel.uid].append((total, core.uid))
    for options in near.values():
        options.sort(key=lambda o: (-o[0], o[1]))

    def clear_best(uid: str, other: str) -> bool:
        options = near[uid]
        return options[0][1] == other and (len(options) == 1 or options[0][0] - options[1][0] >= margin)

    matched: set[str] = set()
    for (c, h), (total, signals) in sorted(edges.items()):
        safe = (total >= auto and Decimal(signals["account"]) == 1
                and Decimal(signals["reference"]) >= Decimal(config["min_auto_reference_similarity"]))
        if safe and clear_best(c, h) and clear_best(h, c):
            result.pair(by_uid[c], by_uid[h], "FUZZY", "FUZZY_MUTUAL_BEST", total, signals)
            matched |= {c, h}
        result.candidates.append({"core_uid": c, "channel_uid": h, "score": total, "signals": signals,
                                  "decision": "AUTO" if c in matched and h in matched else "REVIEW"})

    # Connected groups of unresolved candidates become one review case each.
    open_near = {u: [o for _, o in opts if o not in matched] for u, opts in near.items() if u not in matched}
    seen: set[str] = set()
    for root in sorted(open_near):
        if root in seen or not open_near[root]:
            continue
        stack, component = [root], []
        seen.add(root)
        while stack:
            uid = stack.pop()
            component.append(uid)
            for other in open_near[uid]:
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        ambiguous = any(len(open_near[u]) > 1 for u in component)
        result.decide([by_uid[u] for u in component], "MANUAL_REVIEW",
                      "AMBIGUOUS_CANDIDATES" if ambiguous else "CANDIDATE_BELOW_AUTO_CONTROLS")


def match(txns: list[Txn], rules: dict, rates: list[dict], consumed: frozenset[str] = frozenset()) -> Result:
    """Decide every unconsumed record. `consumed` records are context only."""
    result = Result()
    txns = sorted((t for t in txns if t.txn_type != "SETTLEMENT"), key=lambda t: t.uid)

    identical: dict[tuple, list[Txn]] = defaultdict(list)
    for t in txns:
        identical[t.source, t.source_txn_id, t.channel, t.norm_ref, t.txn_type, t.currency, t.amount,
                  t.txn_time, t.account_ref, t.status].append(t)
    unique: list[Txn] = []
    for group in identical.values():
        keeper = next((t for t in group if t.uid in consumed), group[0])
        unique.append(keeper)
        for extra in group:
            if extra is not keeper and extra.uid not in consumed:
                result.decisions[extra.uid] = Decision(extra.uid, "DUPLICATE_SUSPECTED",
                                                       "IDENTICAL_BUSINESS_CONTENT", keeper.uid, (extra.uid,))

    by_ref: dict[tuple, list[Txn]] = defaultdict(list)
    pool: list[Txn] = []
    for t in unique:
        if t.norm_ref:
            by_ref[t.channel, t.norm_ref].append(t)
        elif t.uid not in consumed:
            pool.append(t)
    for group in by_ref.values():
        free = [t for t in group if t.uid not in consumed]
        cores = [t for t in group if t.source == "core"]
        channels = [t for t in group if t.source != "core"]
        if not free:
            continue
        if len(cores) > 1 or len(channels) > 1:
            result.decide(free, "REFERENCE_CONFLICT", "MULTIPLE_RECORDS_SHARE_REFERENCE")
        elif cores and channels and len(free) == 2:
            _exact_pair(result, cores[0], channels[0], rules, rates)
        elif cores and channels:
            # The counterpart with this reference is already consumed by another match.
            result.decide(free, "REFERENCE_CONFLICT", "REFERENCE_ALREADY_RECONCILED")
        else:
            pool.extend(free)

    _fuzzy(result, [t for t in pool if t.status == "SUCCESS"], rules)

    for t in pool:
        if t.uid in result.decisions:
            continue
        if t.status == "FAILED":
            result.decide([t], "NOT_ELIGIBLE", "STATUS_FAILED")
        elif t.status != "SUCCESS":
            result.decide([t], "MANUAL_REVIEW", f"STATUS_{t.status}")
        elif t.txn_type in ("REVERSAL", "REFUND"):
            result.decide([t], "REVERSAL_PENDING", "NO_COUNTERPART_YET")
        else:
            result.decide([t], "PENDING_COUNTERPART", "NO_COUNTERPART_YET")
    return result


def group_key(category: str, members) -> str:
    return hashlib.sha256(f"{category}|{'|'.join(sorted(members))}".encode()).hexdigest()
