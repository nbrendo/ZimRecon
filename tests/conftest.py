import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text

from zimrecon.matching import Txn
from zimrecon.rules import load_rules

TEST_URL = os.getenv("TEST_DATABASE_URL",
                     "postgresql+psycopg://zimrecon:zimrecon@localhost:5433/zimrecon_test")
T0 = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="session")
def rules():
    return load_rules()


def txn(uid, source="core", ref="ABC123DEF456", amount="100.00", currency="USD", seconds=0, kind="TRANSFER",
        channel="zipit", account="ZRACC0000001", status="SUCCESS", direction="DEBIT", source_id=None) -> Txn:
    return Txn(uid, source if source == "core" else channel, source_id or uid, ref, channel, kind, direction,
               status, currency, Decimal(amount), T0 + timedelta(seconds=seconds), account)


def _reset_database():
    from alembic import command
    from alembic.config import Config

    from zimrecon.config import ROOT
    from zimrecon.db import engine

    # Guard: tests destroy the schema, so only a database named *_test is accepted.
    if not TEST_URL.rsplit("/", 1)[-1].endswith("_test"):
        raise RuntimeError("TEST_DATABASE_URL must point to a database whose name ends in _test")
    engine(TEST_URL).dispose()
    admin = create_engine(TEST_URL)
    with admin.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    admin.dispose()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", TEST_URL)
    command.upgrade(config, "head")


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A freshly migrated database and an isolated raw-file store."""
    try:
        probe = create_engine(TEST_URL, connect_args={"connect_timeout": 3})
        probe.connect().close()
        probe.dispose()
    except Exception as exc:
        if os.getenv("ZIMRECON_REQUIRE_DB"):
            pytest.fail(f"test database unavailable: {exc}")
        pytest.skip("test database unavailable (start it with: docker compose up -d db)")
    monkeypatch.setenv("ZIMRECON_RAW_DIR", str(tmp_path / "raw"))
    _reset_database()
    from zimrecon.db import session_factory
    return session_factory(TEST_URL)
