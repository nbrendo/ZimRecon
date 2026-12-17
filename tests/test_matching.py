from datetime import timedelta
from decimal import Decimal
import random

import pytest

from tests.conftest import T0, txn
from zimrecon.matching import match, transition_allowed

RATE = [{"rate_id": "R1", "base_currency": "USD", "quote_currency": "ZWG", "rate": Decimal("25.5000"),
         "effective_at": T0 - timedelta(hours=1), "rate_source": "SYNTHETIC_TEST"}]


def outcomes(result):
    return {uid: d.outcome for uid, d in result.decisions.items()}


def pair(rules, rates=(), **channel):
    core = channel.pop("core", {})
    return match([txn("c", **core), txn("h", "channel", **channel)], rules, list(rates))


def test_exact_match(rules):
    result = pair(rules)
    assert outcomes(result) == {"c": "MATCHED_EXACT", "h": "MATCHED_EXACT"}
    assert result.matches[0].evidence == {"reference": "ABC123DEF456", "seconds_apart": 0}


@pytest.mark.parametrize("change,outcome", [
    ({"amount": "100.01"}, "AMOUNT_MISMATCH"),
    ({"currency": "ZAR"}, "CURRENCY_MISMATCH"),
    ({"status": "FAILED"}, "MANUAL_REVIEW"),
    ({"kind": "PAYMENT"}, "REFERENCE_CONFLICT"),
    ({"seconds": 901}, "MANUAL_REVIEW"),
])
def test_reference_alone_never_reconciles(rules, change, outcome):
    result = pair(rules, **change)
    assert set(outcomes(result).values()) == {outcome} and not result.matches


def test_time_window_boundary_is_inclusive(rules):
    assert pair(rules, seconds=900).matches


def test_two_counterparts_with_one_reference_conflict(rules):
    result = match([txn("c"), txn("h1", "channel"), txn("h2", "channel", seconds=5)], rules, [])
    assert set(outcomes(result).values()) == {"REFERENCE_CONFLICT"} and not result.matches


def test_identical_record_is_a_suspected_duplicate(rules):
    result = match([txn("c"), txn("h1", "channel", source_id="X"), txn("h2", "channel", source_id="X")], rules, [])
    assert outcomes(result) == {"c": "MATCHED_EXACT", "h1": "MATCHED_EXACT", "h2": "DUPLICATE_SUSPECTED"}


def test_late_duplicate_does_not_displace_the_matched_record(rules):
    result = match([txn("c"), txn("h2", "channel", source_id="X"), txn("h1", "channel", source_id="X")],
                   rules, [], consumed=frozenset({"c", "h2"}))
    assert outcomes(result) == {"h1": "DUPLICATE_SUSPECTED"}


def test_valid_fuzzy_match_records_signals(rules):
    result = pair(rules, ref="ABC123DEF457", seconds=30)
    assert set(outcomes(result).values()) == {"MATCHED_FUZZY"}
    assert set(result.matches[0].evidence) == {"reference", "account", "time"}


@pytest.mark.parametrize("change", [{"ref": ""}, {"ref": "ZZZZZZZZZZZZ"}, {"account": "ZRACC0000002",
                                                                          "ref": "ABC123DEF457"}])
def test_weak_evidence_goes_to_review(rules, change):
    result = pair(rules, **change)
    assert set(outcomes(result).values()) <= {"MANUAL_REVIEW", "PENDING_COUNTERPART"} and not result.matches


def test_ambiguous_candidates_are_rejected_as_one_case(rules):
    records = [txn("c1", ref=""), txn("c2", ref="", seconds=30), txn("h1", "channel", ref="AAAA1111"),
               txn("h2", "channel", ref="BBBB2222", seconds=30)]
    result = match(records, rules, [])
    assert not result.matches
    assert {d.reason for d in result.decisions.values()} == {"AMBIGUOUS_CANDIDATES"}
    assert len({d.group for d in result.decisions.values()}) == 1


def test_sequential_references_with_two_close_candidates_are_not_auto_matched(rules):
    records = [txn("c", ref="ZPT000123"), txn("h1", "channel", ref="ZPT000124"),
               txn("h2", "channel", ref="ZPT000125")]
    assert not match(records, rules, []).matches


def test_known_limit_sequential_reference_single_candidate(rules):
    """Documented risk: same account, amount and time with a near reference is indistinguishable from a typo."""
    result = pair(rules, ref="ABC123DEF450")
    assert result.matches and result.matches[0].method == "FUZZY"


def test_result_does_not_depend_on_input_order(rules):
    rng = random.Random(7)
    records = []
    for i in range(120):
        common = dict(amount=str(10 + i % 6), account=f"ZRACC{i % 4}", seconds=i * 40)
        records += [txn(f"c{i}", ref=f"REF{i:06d}X" if i % 3 else "", **common),
                    txn(f"h{i}", "channel", ref=f"REF{i:06d}" + ("X" if i % 5 else "Y"), **common)]

    def snapshot(items):
        r = match(items, rules, [])
        return outcomes(r), sorted((p.core, p.channel, p.score) for p in r.matches)

    expected = snapshot(records)
    for _ in range(5):
        rng.shuffle(records)
        assert snapshot(records) == expected


def test_missing_counterpart_and_reversal(rules):
    assert outcomes(match([txn("c")], rules, [])) == {"c": "PENDING_COUNTERPART"}
    assert outcomes(match([txn("r", kind="REVERSAL", direction="CREDIT")], rules, [])) == {"r": "REVERSAL_PENDING"}


def test_reversal_and_refund_match_their_own_counterpart(rules):
    for kind in ("REVERSAL", "REFUND"):
        both = dict(kind=kind, direction="CREDIT")
        assert pair(rules, core=both, **both).matches


def fx(rules, rates, ledger="2550.00", seconds=0):
    return match([txn("c", currency="ZWG", amount=ledger, channel="card", seconds=seconds),
                  txn("h", "channel", channel="card", seconds=seconds)], rules, rates)


def test_documented_fx_rule_matches_and_keeps_the_snapshot(rules):
    result = fx(rules, RATE, "2550.04")
    assert result.matches[0].rule_id == "FX_CARD_USD_ZWG"
    assert result.matches[0].evidence["rate_id"] == "R1"
    assert result.matches[0].evidence["fx_difference"] == "0.04"


def test_fx_failures(rules):
    assert fx(rules, RATE, "2550.06").decisions["c"].outcome == "AMOUNT_MISMATCH"
    assert fx(rules, []).decisions["c"].reason == "FX_RATE_MISSING"
    assert fx(rules, [{**RATE[0], "effective_at": T0 - timedelta(hours=25)}]).decisions["c"].reason == "FX_RATE_STALE"
    clash = [RATE[0], {**RATE[0], "rate_id": "R2", "rate": Decimal("26")}]
    assert fx(rules, clash).decisions["c"].reason == "FX_RATE_INCONSISTENT"


def test_rate_must_be_effective_at_the_transaction_time(rules):
    future = {**RATE[0], "rate_id": "R2", "rate": Decimal("30"), "effective_at": T0 + timedelta(seconds=1)}
    assert fx(rules, RATE + [future]).matches[0].evidence["rate_id"] == "R1"
    assert fx(rules, [future]).decisions["c"].reason == "FX_RATE_MISSING"


def test_no_fx_rule_means_no_cross_currency_match(rules):
    result = match([txn("c", currency="ZWG", amount="2550.00"), txn("h", "channel")], rules, RATE)
    assert result.decisions["c"].outcome == "CURRENCY_MISMATCH"


def test_matches_are_terminal_for_the_engine():
    assert not transition_allowed("MATCHED_EXACT", "PENDING_COUNTERPART")
    assert transition_allowed("PENDING_COUNTERPART", "MATCHED_EXACT")
    assert not transition_allowed(None, "FORCED")


def test_pending_status_is_reviewed_not_excluded(rules):
    assert outcomes(match([txn("c", status="PENDING")], rules, [])) == {"c": "MANUAL_REVIEW"}
    both = pair(rules, core={"status": "PENDING"}, status="PENDING")
    assert set(outcomes(both).values()) == {"MANUAL_REVIEW"} and not both.matches


def test_late_true_counterpart_of_a_consumed_reference_is_flagged(rules):
    records = [txn("c"), txn("early", "channel", ref="ABC123DEF450"), txn("late", "channel")]
    result = match(records, rules, [], consumed=frozenset({"c", "early"}))
    assert result.decisions["late"].reason == "REFERENCE_ALREADY_RECONCILED"
