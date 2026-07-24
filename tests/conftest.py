import os
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

from app.database import Base, get_db
from app.main import app
from app.models.exchange_rate import ExchangeRate
from app.services.decimal_utils import D

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg2://settlement:settlement@localhost:5432/settlement_test",
)


@pytest.fixture(scope="session")
def db_engine():
    engine = create_engine(TEST_DATABASE_URL)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture(scope="session")
def db_connection(db_engine):
    with db_engine.connect() as conn:
        yield conn


@pytest.fixture(autouse=True)
def setup_db(db_connection, db_engine):
    transaction = db_connection.begin()
    session = sessionmaker(bind=db_connection)()

    seed_rates(session)

    def override_get_db():
        try:
            yield session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db

    yield session

    session.close()
    transaction.rollback()
    app.dependency_overrides.clear()


@pytest.fixture
def db_session(setup_db):
    yield setup_db


@pytest.fixture
def db_session_factory(db_engine):
    factory = sessionmaker(bind=db_engine, autocommit=False, autoflush=False)
    yield factory


@pytest.fixture
def client(setup_db):
    with TestClient(app) as c:
        yield c


def seed_rates(session):
    from datetime import date
    base = date(2026, 1, 1)
    rates = [
        ("USD", "CNY", D("7.240000"), base, 1),
        ("CNY", "USD", D("0.138122"), base, 1),
        ("USD", "EUR", D("0.920000"), base, 1),
        ("EUR", "USD", D("1.086957"), base, 1),
        ("EUR", "CNY", D("7.869565"), base, 1),
        ("CNY", "EUR", D("0.127077"), base, 1),
    ]
    for from_c, to_c, rate, eff, ver in rates:
        session.add(
            ExchangeRate(
                from_currency=from_c,
                to_currency=to_c,
                rate=rate,
                effective_date=eff,
                version=ver,
            )
        )
    session.flush()
