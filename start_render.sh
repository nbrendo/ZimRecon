#!/bin/sh
set -eu

alembic upgrade head

uvicorn zimrecon.api:app --host 127.0.0.1 --port 8000 &
API_PID=$!

cleanup() {
    kill "$API_PID" 2>/dev/null || true
    wait "$API_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

streamlit run dashboard/app.py \
    --server.address 0.0.0.0 \
    --server.port "${PORT:-10000}" \
    --server.headless true