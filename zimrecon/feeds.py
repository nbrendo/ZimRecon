"""Source feed specifications: how each system names and encodes the same facts."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Feed:
    name: str
    schema_version: str
    columns: dict[str, str]        # canonical field -> source column
    time_format: str               # strptime format, "iso" or "epoch"
    utc_offset_hours: int          # applied when the format carries no offset
    types: dict[str, str]          # source code -> canonical type
    statuses: dict[str, str]
    currencies: dict[str, str] = field(default_factory=lambda: {c: c for c in ("USD", "ZWG", "ZAR")})
    minor_units: bool = False      # amount is an integer number of cents

    @property
    def header(self) -> list[str]:
        return list(self.columns.values())


def _cols(**kw: str) -> dict[str, str]:
    return kw


TYPES = ("TRANSFER", "PAYMENT", "PURCHASE", "CASH_OUT", "REFUND", "REVERSAL", "SETTLEMENT")
CHANNELS = ("zipit", "zimswitch", "card", "mobile_money")

FEEDS = {
    "core": Feed(
        "core", "1",
        _cols(source_txn_id="CBS_TXN_ID", reference="EXT_REF", channel="CHANNEL", txn_type="TRAN_CODE",
              direction="DRCR", amount="AMT", currency="CCY", time="VALUE_DATETIME", account="ACCT_NO",
              branch="BRANCH", status="TRAN_STATUS", original_reference="ORIG_REF",
              settlement_batch="BATCH_REF", merchant="NARRATIVE"),
        "%Y-%m-%d %H:%M:%S", 2,
        {"TRF": "TRANSFER", "PMT": "PAYMENT", "PUR": "PURCHASE", "CSH": "CASH_OUT", "RFD": "REFUND",
         "RVS": "REVERSAL", "STL": "SETTLEMENT"},
        {"POSTED": "SUCCESS", "FAILED": "FAILED", "PENDING": "PENDING"},
    ),
    "zipit": Feed(
        "zipit", "1",
        _cols(source_txn_id="zipit_id", reference="rrn", txn_type="msg_type", amount="amount",
              currency="currency", time="created_at", account="source_account", branch="branch_code",
              status="response_code", original_reference="original_rrn"),
        "iso", 2,
        {"P2P": "TRANSFER", "BILL": "PAYMENT", "REV": "REVERSAL"},
        {"00": "SUCCESS", "51": "FAILED", "09": "PENDING"},
    ),
    "zimswitch": Feed(
        "zimswitch", "1",
        _cols(source_txn_id="switchTxnId", reference="retrievalRef", txn_type="procCode",
              amount="amountMinor", currency="currencyNumeric", time="transmissionEpoch",
              account="cardAccount", branch="terminalBranch", status="respCode",
              original_reference="originalRetrievalRef"),
        "epoch", 0,
        {"00": "PURCHASE", "01": "CASH_OUT", "20": "REFUND", "40": "REVERSAL"},
        {"00": "SUCCESS", "05": "FAILED", "09": "PENDING"},
        currencies={"840": "USD", "924": "ZWG", "710": "ZAR"},
        minor_units=True,
    ),
    "card": Feed(
        "card", "1",
        _cols(source_txn_id="TransactionID", reference="ARN", txn_type="TransactionType", amount="Amount",
              currency="Currency", time="TransactionDateUTC", account="AccountToken", branch="BranchRef",
              status="Status", original_reference="OriginalARN", settlement_batch="SettlementBatch",
              merchant="MerchantName"),
        "%d/%m/%Y %H:%M:%S", 0,
        {"SALE": "PURCHASE", "REFUND": "REFUND", "REVERSAL": "REVERSAL"},
        {"APPROVED": "SUCCESS", "DECLINED": "FAILED", "PENDING": "PENDING"},
    ),
    "mobile_money": Feed(
        "mobile_money", "1",
        _cols(source_txn_id="mm_txn_id", reference="external_reference", txn_type="type", amount="value",
              currency="currency_code", time="timestamp", account="wallet_account", branch="agent_branch",
              status="state", original_reference="original_reference", settlement_batch="settlement_batch"),
        "%Y%m%d%H%M%S", 2,
        {"MERCHANT_PAY": "PAYMENT", "CASHOUT": "CASH_OUT", "SEND": "TRANSFER", "REVERSAL": "REVERSAL"},
        {"COMPLETED": "SUCCESS", "FAILED": "FAILED", "INITIATED": "PENDING"},
    ),
}

SETTLEMENT_COLUMNS = ["settlement_ref", "batch_ref", "currency", "gross_amount", "fee_amount",
                      "net_amount", "txn_count", "settlement_date"]
FX_COLUMNS = ["rate_id", "base_currency", "quote_currency", "rate", "effective_at", "rate_source"]
SETTLEMENT_SOURCES = {"card_settlement": "card", "mobile_money_settlement": "mobile_money"}
ALL_SOURCES = tuple(FEEDS) + tuple(SETTLEMENT_SOURCES) + ("fx",)


def expected_header(source: str) -> list[str]:
    if source in FEEDS:
        return FEEDS[source].header
    return FX_COLUMNS if source == "fx" else SETTLEMENT_COLUMNS
