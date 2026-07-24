"""Pytest fixtures: an isolated SQLite database and a FastAPI test client.

The precise-decimal column types make SQLite exact for money, so the full suite
runs without a Postgres server. Each test gets a fresh schema.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 register tables
from app.database import Base, get_db
from app.main import app


@pytest.fixture()
def engine():
    # StaticPool keeps a single shared in-memory connection so every session and
    # every thread (concurrency test) sees the same database.
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)


@pytest.fixture()
def SessionLocal(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@pytest.fixture()
def db(SessionLocal):
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def client(SessionLocal):
    def _get_db():
        session = SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def seeded_rates(db):
    """Common EUR/CNY -> USD rates used across tests."""
    from app.models import ExchangeRate

    db.add_all(
        [
            ExchangeRate(base_currency="EUR", quote_currency="USD", rate=Decimal("1.08"),
                         effective_date=dt.date(2026, 1, 1), version=1),
            ExchangeRate(base_currency="EUR", quote_currency="USD", rate=Decimal("1.20"),
                         effective_date=dt.date(2026, 6, 1), version=1),
            ExchangeRate(base_currency="EUR", quote_currency="USD", rate=Decimal("1.25"),
                         effective_date=dt.date(2026, 6, 1), version=2),
            ExchangeRate(base_currency="CNY", quote_currency="USD", rate=Decimal("0.14"),
                         effective_date=dt.date(2026, 1, 1), version=1),
        ]
    )
    db.commit()
