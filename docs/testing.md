# Testing

```powershell
docker compose up -d db
pytest -q
```
Database tests use `TEST_DATABASE_URL` (default: `zimrecon_test` on localhost:5433, created by Compose) and **erase it**; the name must end in `_test`. Without a database they are skipped; set `ZIMRECON_REQUIRE_DB=1` to fail instead. The Spark parity test is skipped unless `requirements-spark.txt` and Java are installed.

## Results actually obtained
Linux cloud workspace, Python 3.11.18, PostgreSQL 16.15, Java 21, PySpark 4.1.4: **51 passed, 0 skipped**, 1 deprecation warning from Starlette's test client.

Ground-truth evaluation (after a partial load, then the late files):

| Seed | Events | Source records | Expected pairs | Precision | Recall | False | Missed | Settlement disagreements |
|---|---|---|---|---|---|---|---|---|
| 42 | 2,000 | 4,133 | 1,870 | 1.0 | 1.0 | 0 | 0 | 0 of 42 |
| 42 | 60,000 | 122,728 | 56,448 | 1.0 | 1.0 | 0 | 0 | 0 of 84 |
| 7 | 60,000 | 122,705 | 56,539 | 1.0 | 1.0 | 0 | 0 | 0 of 84 |

**Read these carefully.** The perfect score shows the engine handles the anomalies this generator injects. References are random 12-character strings and amounts are widely spread, so collisions are far rarer than in real data. It is not an estimate of real-world accuracy.

**Not yet verified:** running on Windows, building the Docker images, and the GitHub Actions workflow.
