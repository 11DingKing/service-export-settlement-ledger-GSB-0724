from __future__ import annotations

import os
from collections.abc import Generator
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.database import get_db
from app.main import app
from app.models import Base
from app.seed import seed as seed_fn


DEFAULT_TEST_DB = "postgresql+psycopg://settlement:settlement@localhost:5432/settlement_test"
TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DB)


def _engine_available(url: str) -> bool:
    try:
        eng = create_engine(url, pool_pre_ping=True, future=True)
        with eng.connect() as c:
            c.execute(text("SELECT 1"))
        eng.dispose()
        return True
    except Exception:
        return False


db_available = _engine_available(TEST_DB_URL)


require_db = pytest.mark.skipif(not db_available, reason=f"Postgres not reachable at {TEST_DB_URL}")


# ---- Session-scoped engine / schema bootstrap -----------------------------

def _reset_schema(eng) -> None:
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    Base.metadata.create_all(eng)


@pytest.fixture(scope="session")
def engine():
    if not db_available:
        pytest.skip(f"Postgres not reachable at {TEST_DB_URL}")
    eng = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)
    _reset_schema(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, future=True)
    # seed.py uses `from app.database import SessionLocal` at import time, so we must
    # patch the symbol on the seed module directly.
    import app.database as db_mod
    import app.seed as seed_mod
    prev_engine = db_mod.engine
    prev_sl = db_mod.SessionLocal
    prev_seed_sl = seed_mod.SessionLocal
    db_mod.engine = eng
    db_mod.SessionLocal = TestSession
    seed_mod.SessionLocal = TestSession
    try:
        seed_fn()
    finally:
        db_mod.engine = prev_engine
        db_mod.SessionLocal = prev_sl
        seed_mod.SessionLocal = prev_seed_sl
    yield eng
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    eng.dispose()


@pytest.fixture(scope="session")
def TestSession(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


# ---- Function-scoped clean database --------------------------------------

_TABLES = [
    "journal_lines", "journal_entries",
    "payment_allocations", "refunds", "reversals", "payments",
    "invoice_lines", "invoices",
    "charge_lines", "milestones", "discount_tiers", "tiered_discounts",
    "fx_rates", "fx_versions", "contracts",
]


def _truncate(session: Session) -> None:
    for t in _TABLES:
        session.execute(text(f"TRUNCATE TABLE {t} RESTART IDENTITY CASCADE"))
    session.commit()


@pytest.fixture()
def db(engine, TestSession) -> Generator[Session, None, None]:
    session = TestSession()
    _truncate(session)
    # re-seed FX + STD_VOLUME for every test (patches the symbol seed uses)
    import app.database as db_mod
    import app.seed as seed_mod
    prev_engine = db_mod.engine
    prev_sl = db_mod.SessionLocal
    prev_seed_sl = seed_mod.SessionLocal
    db_mod.engine = engine
    db_mod.SessionLocal = TestSession
    seed_mod.SessionLocal = TestSession
    try:
        seed_fn()
    finally:
        db_mod.engine = prev_engine
        db_mod.SessionLocal = prev_sl
        seed_mod.SessionLocal = prev_seed_sl
    yield session
    session.close()


@pytest.fixture()
def client(engine, TestSession, db) -> Generator[TestClient, None, None]:
    # db fixture ensures a clean schema + seed per test
    def _get_db_override():
        s = TestSession()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = _get_db_override
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# ---- Helpers -------------------------------------------------------------

def D(x) -> Decimal:
    return Decimal(str(x))


def make_contract(client: TestClient, ccy: str = "USD", total: str = "100000") -> int:
    r = client.post("/api/v1/contracts", json={
        "customer_name": "Acme Overseas",
        "contract_ccy": ccy,
        "signed_date": "2026-02-01",
        "total_amount": total,
        "description": "test contract",
    })
    assert r.status_code == 200, r.text
    return r.json()["id"]


def make_charge(client: TestClient, cid: int, *, charge_type: str = "EQUIPMENT",
                qty=10, price="8000", discount_pct="0", sla_penalty_pct="0",
                tiered_discount_id=None,
                billing_mode="FIXED_PREPAYMENT",
                charge_date="2026-03-05") -> int:
    payload = {
        "charge_type": charge_type,
        "billing_mode": billing_mode,
        "description": "test charge",
        "quantity": qty,
        "unit_price": price,
        "discount_pct": discount_pct,
        "sla_penalty_pct": sla_penalty_pct,
        "charge_date": charge_date,
    }
    if tiered_discount_id is not None:
        payload["tiered_discount_id"] = tiered_discount_id
    r = client.post(f"/api/v1/billing/contracts/{cid}/charges", json=payload)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def make_invoice(client: TestClient, cid: int, ids: list[int], *, ccy: str = "USD",
                 issue_date="2026-03-10", due_date="2026-04-10",
                 tax: str = "0", issue: bool = True) -> dict:
    r = client.post("/api/v1/invoices", json={
        "contract_id": cid,
        "invoice_ccy": ccy,
        "issue_date": issue_date,
        "due_date": due_date,
        "charge_line_ids": ids,
        "tax_amount": tax,
        "memo": "inv",
    })
    assert r.status_code == 200, r.text
    inv = r.json()
    if issue:
        r2 = client.post(f"/api/v1/invoices/{inv['id']}/issue", json={
            "issue_date": issue_date, "due_date": due_date,
        })
        assert r2.status_code == 200, r2.text
        inv = r2.json()
    return inv
