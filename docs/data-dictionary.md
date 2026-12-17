# Data dictionary

Generated from `zimrecon/db.py`. The migration in `migrations/versions/` is the authoritative DDL.

Money is `NUMERIC(18,2)`, rates `NUMERIC(20,10)`, timestamps are timezone-aware UTC, business dates are Africa/Harare.

## audit_events

| Column | Type | Null | Key |
|---|---|---|---|
| id | INTEGER | no | PK |
| event_key | VARCHAR(200) | no |  |
| ts | DATETIME | no |  |
| actor | VARCHAR(80) | no |  |
| actor_type | VARCHAR(6) | no |  |
| action | VARCHAR(40) | no |  |
| entity_type | VARCHAR(20) | no |  |
| entity_id | VARCHAR(80) | no |  |
| detail | JSON | no |  |

## batches

| Column | Type | Null | Key |
|---|---|---|---|
| id | VARCHAR(32) | no | PK |
| source | VARCHAR(40) | no |  |
| file_name | VARCHAR(255) | no |  |
| checksum | VARCHAR(64) | no |  |
| stored_path | TEXT | no |  |
| schema_version | VARCHAR(10) | no |  |
| business_date | DATE | yes |  |
| received_at | DATETIME | no |  |
| is_late | BOOLEAN | no |  |
| status | VARCHAR(12) | no |  |
| total_rows | INTEGER | no |  |
| accepted_rows | INTEGER | no |  |
| rejected_rows | INTEGER | no |  |
| attempts | INTEGER | no |  |
| error | TEXT | yes |  |

## exceptions

| Column | Type | Null | Key |
|---|---|---|---|
| id | INTEGER | no | PK |
| key | VARCHAR(64) | no |  |
| category | VARCHAR(24) | no |  |
| severity | VARCHAR(8) | no |  |
| status | VARCHAR(24) | no |  |
| currency | VARCHAR(3) | no |  |
| amount | NUMERIC(18, 2) | no |  |
| counterpart_amount | NUMERIC(18, 2) | yes |  |
| txn_uids | JSON | no |  |
| batch_ids | JSON | no |  |
| rules_version | VARCHAR(20) | no |  |
| reason | TEXT | no |  |
| evidence | JSON | no |  |
| assignee | VARCHAR(80) | yes |  |
| resolution_notes | TEXT | yes |  |
| first_seen | DATETIME | no |  |
| last_updated | DATETIME | no |  |

## runs

| Column | Type | Null | Key |
|---|---|---|---|
| id | VARCHAR(32) | no | PK |
| fingerprint | VARCHAR(64) | no |  |
| as_of | DATE | no |  |
| rules_version | VARCHAR(20) | no |  |
| rules_hash | VARCHAR(64) | no |  |
| rules_snapshot | JSON | no |  |
| actor | VARCHAR(80) | no |  |
| started_at | DATETIME | no |  |
| finished_at | DATETIME | yes |  |
| status | VARCHAR(12) | no |  |
| summary | JSON | no |  |

## fx_rates

| Column | Type | Null | Key |
|---|---|---|---|
| rate_id | VARCHAR(64) | no | PK |
| base_currency | VARCHAR(3) | no |  |
| quote_currency | VARCHAR(3) | no |  |
| rate | NUMERIC(20, 10) | no |  |
| effective_at | DATETIME | no |  |
| rate_source | VARCHAR(40) | no |  |
| batch_id | VARCHAR(32) | no | FK batches.id |

## raw_records

| Column | Type | Null | Key |
|---|---|---|---|
| id | VARCHAR(32) | no | PK |
| batch_id | VARCHAR(32) | no | FK batches.id |
| row_number | INTEGER | no |  |
| row_hash | VARCHAR(64) | no |  |
| payload | JSON | no |  |
| accepted | BOOLEAN | no |  |
| reasons | JSON | no |  |

## settlement_results

| Column | Type | Null | Key |
|---|---|---|---|
| id | INTEGER | no | PK |
| run_id | VARCHAR(32) | no | FK runs.id |
| batch_ref | VARCHAR(64) | no |  |
| channel | VARCHAR(20) | no |  |
| currency | VARCHAR(3) | no |  |
| status | VARCHAR(24) | no |  |
| reason | TEXT | no |  |
| gross | NUMERIC(18, 2) | no |  |
| fee | NUMERIC(18, 2) | no |  |
| net | NUMERIC(18, 2) | no |  |
| posted | NUMERIC(18, 2) | no |  |
| evidence | JSON | no |  |

## settlement_statements

| Column | Type | Null | Key |
|---|---|---|---|
| uid | VARCHAR(32) | no | PK |
| batch_id | VARCHAR(32) | no | FK batches.id |
| channel | VARCHAR(20) | no |  |
| settlement_ref | VARCHAR(80) | no |  |
| batch_ref | VARCHAR(64) | no |  |
| currency | VARCHAR(3) | no |  |
| gross | NUMERIC(18, 2) | no |  |
| fee | NUMERIC(18, 2) | no |  |
| net | NUMERIC(18, 2) | no |  |
| txn_count | INTEGER | no |  |
| settlement_date | DATE | no |  |

## transactions

| Column | Type | Null | Key |
|---|---|---|---|
| uid | VARCHAR(32) | no | PK |
| batch_id | VARCHAR(32) | no | FK batches.id |
| source | VARCHAR(20) | no |  |
| source_txn_id | VARCHAR(64) | no |  |
| reference | VARCHAR(128) | no |  |
| norm_ref | VARCHAR(128) | no |  |
| channel | VARCHAR(20) | no |  |
| txn_type | VARCHAR(12) | no |  |
| direction | VARCHAR(6) | no |  |
| status | VARCHAR(8) | no |  |
| currency | VARCHAR(3) | no |  |
| amount | NUMERIC(18, 2) | no |  |
| txn_time | DATETIME | no |  |
| business_date | DATE | no |  |
| account_ref | VARCHAR(40) | no |  |
| branch | VARCHAR(20) | no |  |
| merchant | VARCHAR(200) | no |  |
| original_ref | VARCHAR(128) | no |  |
| settlement_batch | VARCHAR(64) | no |  |
| outcome | VARCHAR(24) | yes |  |
| reason | TEXT | yes |  |
| counterpart_uid | VARCHAR(32) | yes |  |
| held | BOOLEAN | no |  |

## candidates

| Column | Type | Null | Key |
|---|---|---|---|
| id | INTEGER | no | PK |
| run_id | VARCHAR(32) | no | FK runs.id |
| core_uid | VARCHAR(32) | no | FK transactions.uid |
| channel_uid | VARCHAR(32) | no | FK transactions.uid |
| score | NUMERIC(6, 4) | no |  |
| signals | JSON | no |  |
| decision | VARCHAR(8) | no |  |

## decisions

| Column | Type | Null | Key |
|---|---|---|---|
| id | INTEGER | no | PK |
| run_id | VARCHAR(32) | yes | FK runs.id |
| txn_uid | VARCHAR(32) | no | FK transactions.uid |
| outcome | VARCHAR(24) | no |  |
| reason | TEXT | no |  |
| counterpart_uid | VARCHAR(32) | yes |  |
| created_at | DATETIME | no |  |

## matches

| Column | Type | Null | Key |
|---|---|---|---|
| id | INTEGER | no | PK |
| run_id | VARCHAR(32) | no | FK runs.id |
| core_uid | VARCHAR(32) | no | FK transactions.uid |
| channel_uid | VARCHAR(32) | no | FK transactions.uid |
| method | VARCHAR(16) | no |  |
| rule_id | VARCHAR(40) | no |  |
| score | NUMERIC(6, 4) | no |  |
| evidence | JSON | no |  |
| active | BOOLEAN | no |  |
| created_at | DATETIME | no |  |
