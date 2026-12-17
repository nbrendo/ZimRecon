from decimal import Decimal

import pytest

from zimrecon.money import MoneyError, parse_amount, round_money
from zimrecon.validation import standardise


@pytest.mark.parametrize("value,expected", [("2.125", "2.12"), ("2.135", "2.14"), ("-2.125", "-2.12"),
                                            ("0.005", "0.00")])
def test_round_half_even_boundaries(value, expected):
    assert round_money(Decimal(value), "USD") == Decimal(expected)


def test_floats_and_excess_precision_are_rejected():
    with pytest.raises(TypeError):
        round_money(1.1, "USD")
    for bad in ("1.001", "0", "-1", "NaN", "Infinity", "abc", "1e20"):
        with pytest.raises(MoneyError):
            parse_amount(bad, "USD")
    with pytest.raises(MoneyError):
        parse_amount("1.00", "XXX")


SWITCH = {"switchTxnId": "S1", "retrievalRef": "ab-12", "procCode": "00", "amountMinor": "12345",
          "currencyNumeric": "924", "transmissionEpoch": "1793570400", "cardAccount": "ZRACC1",
          "terminalBranch": "BR001", "respCode": "00", "originalRetrievalRef": ""}


def test_standardises_heterogeneous_encoding():
    record, reasons = standardise("zimswitch", SWITCH)
    assert reasons == []
    assert (record["amount"], record["currency"], record["norm_ref"]) == (Decimal("123.45"), "ZWG", "AB12")


def test_business_date_uses_harare_time():
    record, _ = standardise("zimswitch", {**SWITCH, "transmissionEpoch": "1793572200"})
    assert record["txn_time"].hour == 22 and record["business_date"] > record["txn_time"].date()


def test_every_failure_has_a_reason():
    record, reasons = standardise("zimswitch", {**SWITCH, "amountMinor": "#CORRUPT", "currencyNumeric": "999",
                                                "transmissionEpoch": "yesterday", "switchTxnId": ""})
    assert record is None
    assert reasons == ["missing:source_txn_id", "unknown_currency", "invalid_amount", "invalid_time"]
