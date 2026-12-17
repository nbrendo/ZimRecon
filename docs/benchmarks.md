# Benchmarks

```powershell
python benchmarks/benchmark.py --url postgresql+psycopg://zimrecon:zimrecon@localhost:5433/zimrecon_test --events 5000 25000 60000
```
Erases the target database. Add `--engine spark` for Spark. Each size runs in a new process; data is 14 days (100 files). Ingestion is file by file. Peak memory is sampled RSS of the Python process and its children, including the Spark JVM but excluding PostgreSQL.

**Machine:** Linux 6.18 VM, 2 logical CPUs, 7.8 GiB RAM, local PostgreSQL 16.15, Python 3.11.18, SQLAlchemy 2.1.10, psycopg 3.3.10, PySpark 4.1.4. Single runs, so expect variation.

## Python engine (seconds)
| Source records | Ingest total | Records/s | Validate + transform | Ingest writes | Run load | Matching | Run writes | Peak MB |
|---|---|---|---|---|---|---|---|---|
| 10,346 | 2.60 | 3,985 | 0.29 | 1.83 | 0.16 | 0.08 | 1.63 | 115 |
| 51,160 | 8.40 | 6,089 | 1.15 | 6.76 | 0.59 | 0.67 | 8.25 | 256 |
| 122,728 | 19.98 | 6,141 | 3.16 | 16.19 | 1.63 | 1.72 | 20.22 | 507 |

## Spark engine (measured before four small matching and reporting fixes; transform code unchanged)
| Source records | Ingest total | Records/s | Validate + transform | Peak MB |
|---|---|---|---|---|
| 10,346 | 51.40 | 201 | 49.01 | 1,072 |
| 51,160 | 58.98 | 867 | 51.31 | 1,147 |
| 122,728 | 67.72 | 1,812 | 50.16 | 1,326 |

Retrying all 100 files took about 0.2 s and every one was detected as a duplicate.

## Findings
- **Database writes dominate** (ingestion and run). Next steps would be `COPY` for bulk loads and set-based updates.
- **Spark costs about 50 s regardless of size** here: one small job per file. It would need far larger files, or one job over many files, to pay off. No crossover was measured.
