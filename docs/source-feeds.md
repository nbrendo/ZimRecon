# Source feed specifications

Generated from `zimrecon/feeds.py`. UTF-8 CSV with a header row; column order is free, missing or extra columns fail the file.
File names end in `_YYYYMMDD.csv`. All five systems are simulations.

## core (schema 1)

- Time: `%Y-%m-%d %H:%M:%S` at UTC+2
- Amount: decimal, at most 2 places
- Types: `TRF`=TRANSFER, `PMT`=PAYMENT, `PUR`=PURCHASE, `CSH`=CASH_OUT, `RFD`=REFUND, `RVS`=REVERSAL, `STL`=SETTLEMENT
- Statuses: `POSTED`=SUCCESS, `FAILED`=FAILED, `PENDING`=PENDING
- Currencies: `USD`=USD, `ZWG`=ZWG, `ZAR`=ZAR

| Canonical field | Source column |
|---|---|
| source_txn_id | `CBS_TXN_ID` |
| reference | `EXT_REF` |
| channel | `CHANNEL` |
| txn_type | `TRAN_CODE` |
| direction | `DRCR` |
| amount | `AMT` |
| currency | `CCY` |
| time | `VALUE_DATETIME` |
| account | `ACCT_NO` |
| branch | `BRANCH` |
| status | `TRAN_STATUS` |
| original_reference | `ORIG_REF` |
| settlement_batch | `BATCH_REF` |
| merchant | `NARRATIVE` |

## zipit (schema 1)

- Time: ISO 8601 with offset
- Amount: decimal, at most 2 places
- Types: `P2P`=TRANSFER, `BILL`=PAYMENT, `REV`=REVERSAL
- Statuses: `00`=SUCCESS, `51`=FAILED, `09`=PENDING
- Currencies: `USD`=USD, `ZWG`=ZWG, `ZAR`=ZAR

| Canonical field | Source column |
|---|---|
| source_txn_id | `zipit_id` |
| reference | `rrn` |
| txn_type | `msg_type` |
| amount | `amount` |
| currency | `currency` |
| time | `created_at` |
| account | `source_account` |
| branch | `branch_code` |
| status | `response_code` |
| original_reference | `original_rrn` |

## zimswitch (schema 1)

- Time: Unix epoch seconds
- Amount: integer cents
- Types: `00`=PURCHASE, `01`=CASH_OUT, `20`=REFUND, `40`=REVERSAL
- Statuses: `00`=SUCCESS, `05`=FAILED, `09`=PENDING
- Currencies: `840`=USD, `924`=ZWG, `710`=ZAR

| Canonical field | Source column |
|---|---|
| source_txn_id | `switchTxnId` |
| reference | `retrievalRef` |
| txn_type | `procCode` |
| amount | `amountMinor` |
| currency | `currencyNumeric` |
| time | `transmissionEpoch` |
| account | `cardAccount` |
| branch | `terminalBranch` |
| status | `respCode` |
| original_reference | `originalRetrievalRef` |

## card (schema 1)

- Time: `%d/%m/%Y %H:%M:%S` at UTC+0
- Amount: decimal, at most 2 places
- Types: `SALE`=PURCHASE, `REFUND`=REFUND, `REVERSAL`=REVERSAL
- Statuses: `APPROVED`=SUCCESS, `DECLINED`=FAILED, `PENDING`=PENDING
- Currencies: `USD`=USD, `ZWG`=ZWG, `ZAR`=ZAR

| Canonical field | Source column |
|---|---|
| source_txn_id | `TransactionID` |
| reference | `ARN` |
| txn_type | `TransactionType` |
| amount | `Amount` |
| currency | `Currency` |
| time | `TransactionDateUTC` |
| account | `AccountToken` |
| branch | `BranchRef` |
| status | `Status` |
| original_reference | `OriginalARN` |
| settlement_batch | `SettlementBatch` |
| merchant | `MerchantName` |

## mobile_money (schema 1)

- Time: `%Y%m%d%H%M%S` at UTC+2
- Amount: decimal, at most 2 places
- Types: `MERCHANT_PAY`=PAYMENT, `CASHOUT`=CASH_OUT, `SEND`=TRANSFER, `REVERSAL`=REVERSAL
- Statuses: `COMPLETED`=SUCCESS, `FAILED`=FAILED, `INITIATED`=PENDING
- Currencies: `USD`=USD, `ZWG`=ZWG, `ZAR`=ZAR

| Canonical field | Source column |
|---|---|
| source_txn_id | `mm_txn_id` |
| reference | `external_reference` |
| txn_type | `type` |
| amount | `value` |
| currency | `currency_code` |
| time | `timestamp` |
| account | `wallet_account` |
| branch | `agent_branch` |
| status | `state` |
| original_reference | `original_reference` |
| settlement_batch | `settlement_batch` |

Core `DRCR` is `D` or `C`. Channel feeds derive direction: refunds and reversals are CREDIT, everything else DEBIT.

## Settlement statements (`card_settlement`, `mobile_money_settlement`)

`settlement_ref`, `batch_ref`, `currency`, `gross_amount`, `fee_amount`, `net_amount`, `txn_count`, `settlement_date`

## Exchange rates (`fx`)

`rate_id`, `base_currency`, `quote_currency`, `rate`, `effective_at`, `rate_source`

Rates are synthetic test data. `rate_id` is unique; a file reusing one fails as a whole.
