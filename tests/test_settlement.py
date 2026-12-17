from decimal import Decimal
from types import SimpleNamespace

from tests.conftest import txn
from zimrecon.settlement import evaluate

D = Decimal


def statement(gross="90.00", fee="1.35", net="88.65", count=2, currency="USD"):
    return SimpleNamespace(currency=currency, gross=D(gross), fee=D(fee), net=D(net), txn_count=count)


def posting(uid, amount):
    return SimpleNamespace(uid=uid, source_txn_id=uid, amount=D(amount), direction="CREDIT", currency="USD")


SALE = txn("s", "channel", channel="card", kind="PURCHASE")
REFUND = txn("r", "channel", channel="card", kind="REFUND", direction="CREDIT", amount="10.00")


def run(rules, statements, postings, channel="card"):
    return evaluate("STL-1", channel, "USD", [SALE, REFUND], statements, postings, rules)


def test_gross_fee_net_and_refund(rules):
    result = run(rules, [statement()], [posting("p", "88.65")])
    assert (result.status, result.gross, result.fee, result.net) == ("SETTLED", D("90.00"), D("1.35"), D("88.65"))


def test_split_postings_and_exact_redelivery(rules):
    parts = [posting("p1", "44.00"), posting("p2", "44.65"), posting("p2", "44.65")]
    assert run(rules, [statement(), statement()], parts).status == "SETTLED"


def test_partial_only_where_the_rule_allows(rules):
    assert run(rules, [statement()], [posting("p", "40.00")]).status == "PARTIALLY_SETTLED"
    mobile = statement(fee="0.90", net="89.10")
    assert run(rules, [mobile], [posting("p", "40.00")], "mobile_money").status == "SETTLEMENT_MISMATCH"


def test_mismatch_and_pending_cases(rules):
    assert run(rules, [statement(fee="3.85", net="86.15")], []).reason == "STATEMENT_DIFFERS:fee,net"
    assert run(rules, [statement(), statement(net="1.00")], []).reason == "CONFLICTING_STATEMENTS"
    assert run(rules, [statement()], [posting("p", "99.00")]).status == "SETTLEMENT_MISMATCH"
    assert run(rules, [], []).status == "PENDING_COUNTERPART"
    assert run(rules, [statement()], []).status == "PENDING_COUNTERPART"
