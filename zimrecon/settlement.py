"""Many-to-one settlement rules: channel transactions -> statement -> ledger postings."""
from dataclasses import dataclass, field
from decimal import Decimal

from .money import round_money

ZERO = Decimal("0.00")


@dataclass
class SettlementOutcome:
    batch_ref: str
    channel: str
    currency: str
    status: str  # SETTLED | PARTIALLY_SETTLED | PENDING_COUNTERPART | SETTLEMENT_MISMATCH
    reason: str
    gross: Decimal
    fee: Decimal
    net: Decimal
    posted: Decimal
    evidence: dict = field(default_factory=dict)


def evaluate(batch_ref: str, channel: str, currency: str, txns: list, statements: list, postings: list,
             rules: dict) -> SettlementOutcome:
    """txns: successful non-duplicate channel records; postings: ledger SETTLEMENT records."""
    rule = rules["settlement"][channel]
    rate = Decimal(rule["fee_rate"])
    signed = [t.amount if t.direction == "DEBIT" else -t.amount for t in txns if t.currency == currency]
    gross = sum(signed, ZERO)
    fee = sum((round_money(a * rate, currency) for a in signed), ZERO)
    net = gross - fee
    unique = {(p.source_txn_id, p.amount, p.direction, p.currency): p for p in postings}
    posted = sum((p.amount if p.direction == "CREDIT" else -p.amount for p in unique.values()), ZERO)
    evidence = {"rule": f"SETTLEMENT_{channel}", "fee_rate": str(rate), "transaction_count": len(signed),
                "posting_uids": sorted(p.uid for p in unique.values())}

    def done(status: str, reason: str) -> SettlementOutcome:
        return SettlementOutcome(batch_ref, channel, currency, status, reason, gross, fee, net, posted, evidence)

    versions = {(s.currency, s.gross, s.fee, s.net, s.txn_count) for s in statements}
    if not versions:
        return done("PENDING_COUNTERPART", "STATEMENT_NOT_RECEIVED")
    if len(versions) > 1:
        return done("SETTLEMENT_MISMATCH", "CONFLICTING_STATEMENTS")
    s_currency, s_gross, s_fee, s_net, s_count = versions.pop()
    evidence["statement"] = {"gross": str(s_gross), "fee": str(s_fee), "net": str(s_net), "count": s_count}
    wrong = [name for name, ok in (("currency", s_currency == currency), ("gross", s_gross == gross),
                                   ("fee", s_fee == fee), ("net", s_net == net), ("count", s_count == len(signed)))
             if not ok]
    if any(p.currency != currency for p in unique.values()):
        wrong.append("posting_currency")
    if wrong:
        return done("SETTLEMENT_MISMATCH", "STATEMENT_DIFFERS:" + ",".join(wrong))
    if not unique:
        return done("PENDING_COUNTERPART", "LEDGER_POSTING_NOT_RECEIVED")
    if posted == net:
        return done("SETTLED", "POSTED_EQUALS_NET")
    if ZERO < posted < net and rule["allow_partial"]:
        return done("PARTIALLY_SETTLED", f"OUTSTANDING:{net - posted}")
    return done("SETTLEMENT_MISMATCH", f"POSTED_MINUS_NET:{posted - net}")
