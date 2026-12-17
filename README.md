# ZimRecon

Multi-currency financial reconciliation over **entirely synthetic** banking and payment data: a core ledger against simulated ZIPIT, ZimSwitch, card and mobile money feeds, plus settlement statements and test exchange rates.

> **Disclaimer.** Every institution, customer, account, transaction and rate is fictional. The project has no connection to ZIPIT, ZimSwitch, any card network, mobile money provider or bank. It is a portfolio project, not production software.

## Architecture

```mermaid
flowchart LR
  G[Seeded generator<br/>+ ground truth] --> F[CSV feeds]
  F --> I[Ingestion<br/>checksum, schema, row rules]
  I --> R[(RAW<br/>immutable rows + files)]
  I --> S[(STANDARDISED<br/>transactions, fx, statements)]
  S --> M[Matching<br/>exact, fuzzy, FX]
  S --> T[Settlement rules]
  M --> C[(RECONCILIATION<br/>runs, matches, decisions)]
  T --> C
  C --> E[Exception queue]
  I & M & T & E --> A[(Audit, append-only)]
  C & E & A --> API[FastAPI] --> UI[Streamlit]
```

PostgreSQL is the only operational store. Standardisation has a pure-Python implementation (default) and an equivalent PySpark one (optional). Matching runs in Python over the loaded records. See [docs/architecture.md](docs/architecture.md).

## Setup (Windows PowerShell)

Needs Python 3.11 and Docker Desktop (start it from the Start menu and wait until it reports running).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env          # then change the API keys in .env
docker compose up -d db              # PostgreSQL on localhost:5433
alembic upgrade head
pytest -q
```

Linux and macOS are the same apart from `source .venv/bin/activate` and `cp`.

## Demonstration: late files and reruns

```powershell
python -m zimrecon.cli generate --events 2000
python -m zimrecon.cli ingest data/generated --until 2026-11-06   # late files have not arrived
python -m zimrecon.cli reconcile --as-of 2026-11-06
python -m zimrecon.cli ingest data/generated                      # the rest arrives; repeats are detected
python -m zimrecon.cli reconcile --as-of 2026-11-30
python -m zimrecon.cli reconcile --as-of 2026-11-30               # same inputs: the run is reused
python -m zimrecon.cli evaluate data/generated/ground_truth.json
python -m zimrecon.cli report exceptions
```

Then, in two terminals (both with the virtual environment active):

```powershell
uvicorn zimrecon.api:app --port 8000      # API docs at http://localhost:8000/docs
streamlit run dashboard/app.py            # http://localhost:8501, sign in with a key from .env
```

Use a fresh database (`docker compose down -v`, then repeat setup) before loading a differently configured dataset.

For 100k+ source records use `--events 60000 --days 14`. `--config file.json` overrides any generator default (volumes, currency mix, failure, late and anomaly rates).

## All in Docker

`docker compose up -d --build` starts the database, API and dashboard. Then run CLI commands with `docker compose exec api python -m zimrecon.cli ...`.

## Optional Spark engine

`pip install -r requirements-spark.txt` (needs Java 17 or 21), then `ingest ... --engine spark`. It gives the same results and is **slower** at the sizes measured (see [benchmarks](docs/benchmarks.md)). Native Windows Spark has not been tested; use Docker with `WITH_SPARK=1` in `.env`.

## Layout

| Path | Contents |
|---|---|
| `zimrecon/generator.py`, `feeds.py` | Synthetic data, source specifications |
| `zimrecon/ingestion.py`, `validation.py`, `spark_engine.py` | Ingestion, validation, standardisation |
| `zimrecon/matching.py`, `settlement.py`, `reconcile.py` | Rules and runs |
| `zimrecon/exceptions.py`, `audit.py`, `reporting.py` | Workflow, audit, metrics |
| `zimrecon/api.py`, `dashboard/app.py` | Serving layer |
| `config/rules.yaml`, `migrations/` | Versioned rules, schema |
| `tests/`, `benchmarks/` | Verification |

## Documentation

[Architecture](docs/architecture.md) · [Matching rules and methodology](docs/matching-rules.md) · [Source feeds](docs/source-feeds.md) · [Data dictionary](docs/data-dictionary.md) · [Testing](docs/testing.md) · [Benchmarks](docs/benchmarks.md) · [Security and limitations](docs/security.md)
