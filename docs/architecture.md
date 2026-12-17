# Architecture and design decisions

## Layers
- **Raw:** the original file is stored under its SHA-256; every row is stored as received in `raw_records`, accepted or not, with rejection reasons. A trigger blocks UPDATE, DELETE and TRUNCATE.
- **Standardised:** `transactions`, `settlement_statements`, `fx_rates`. Each row keeps its source ID, reference and batch.
- **Reconciliation:** `runs` (with a full rules snapshot and hash), `matches`, `candidates`, `decisions` (history), `settlement_results` (history).
- **Serving:** `exceptions`, `audit_events`, SQL aggregates, API, dashboard, CSV.

## Decisions
| Decision | Reason |
|---|---|
| PostgreSQL only, no second engine for tests | Partial unique indexes, triggers and exact numerics are part of correctness |
| Python standardisation by default, Spark optional | One readable reference; a parity test holds Spark to it; native Windows Spark is fragile |
| Matching outside Spark | Order-independent decisions need a global view; measured matching time is under 2 s at 123k records |
| Score every candidate, then decide | No greedy, order-dependent consumption |
| Match result and investigation status are separate | Resolving an exception never turns an unmatched record into a matched one |
| Run fingerprint = rules + as-of date + batch checksums | A rerun with nothing new changes nothing |

## State machines
**Transaction outcome** (engine): any non-matched outcome may change to any other; `MATCHED_EXACT` and `MATCHED_FUZZY` are terminal. Only an operator's unmatch moves them to `MANUAL_REVIEW`, and holds both records from re-matching.

Outcomes: `MATCHED_EXACT`, `MATCHED_FUZZY`, `PENDING_COUNTERPART`, `AMOUNT_MISMATCH`, `CURRENCY_MISMATCH`, `DUPLICATE_SUSPECTED`, `REFERENCE_CONFLICT`, `REVERSAL_PENDING`, `MANUAL_REVIEW`, `NOT_ELIGIBLE`. Ledger settlement postings instead carry `SETTLED`, `PARTIALLY_SETTLED`, `PENDING_COUNTERPART`, `SETTLEMENT_MISMATCH` or `MANUAL_REVIEW`.

**Exception status:** `OPEN` → `ASSIGNED` / `INVESTIGATING` / `ESCALATED` → `RESOLVED_WITH_EVIDENCE` → `REOPENED`. The engine may set `CLOSED_BY_ENGINE` when the condition disappears (for example a late counterpart) and reopen it if the condition returns. It never alters a human resolution. The exact table is `ACTIONS` in `zimrecon/exceptions.py`.

## Schema and migrations
`alembic upgrade head` creates the schema; `alembic check` reports drift from the models. See the [data dictionary](data-dictionary.md).
