
#!/bin/sh
set -eu

echo "=== Running database migrations ==="
alembic upgrade head

# Optional one-time bootstrap for synthetic demo data.
# Enable with ZIMRECON_BOOTSTRAP_DEMO=1 in Render.
if [ "${ZIMRECON_BOOTSTRAP_DEMO:-0}" = "1" ]; then
    echo "=== Generating synthetic reconciliation data ==="
    python -m zimrecon.cli generate --events 2000

    echo "=== Ingesting generated data ==="
    python -m zimrecon.cli ingest data/generated

    echo "=== Running reconciliation ==="
    python -m zimrecon.cli reconcile --as-of 2026-11-30

    echo "=== Demo data bootstrap completed successfully ==="
fi

echo "=== Starting ZimRecon API ==="
uvicorn zimrecon.api:app \
    --host 127.0.0.1 \
    --port 8000 &
API_PID=$!

cleanup() {
    echo "=== Shutting down ZimRecon API ==="
    kill "$API_PID" 2>/dev/null || true
    wait "$API_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "=== Starting ZimRecon dashboard ==="
streamlit run dashboard/app.py \
    --server.address 0.0.0.0 \
    --server.port "${PORT:-10000}" \
    --server.headless true
