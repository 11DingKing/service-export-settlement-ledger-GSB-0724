from datetime import date
from decimal import Decimal

from app.database import SyncSessionLocal
from app.models.exchange_rate import ExchangeRate
from app.services.decimal_utils import D


def seed():
    db = SyncSessionLocal()
    try:
        existing = db.query(ExchangeRate).first()
        if existing:
            print("Seed data already exists, skipping.")
            return

        base_date = date(2026, 1, 1)

        rates = [
            ("USD", "CNY", D("7.240000"), base_date, 1),
            ("CNY", "USD", D("0.138122"), base_date, 1),
            ("USD", "EUR", D("0.920000"), base_date, 1),
            ("EUR", "USD", D("1.086957"), base_date, 1),
            ("EUR", "CNY", D("7.869565"), base_date, 1),
            ("CNY", "EUR", D("0.127077"), base_date, 1),
            ("USD", "JPY", D("148.500000"), base_date, 1),
            ("JPY", "USD", D("0.006734"), base_date, 1),
            ("USD", "GBP", D("0.790000"), base_date, 1),
            ("GBP", "USD", D("1.265823"), base_date, 1),
        ]

        for from_c, to_c, rate, eff_date, ver in rates:
            db.add(
                ExchangeRate(
                    from_currency=from_c,
                    to_currency=to_c,
                    rate=rate,
                    effective_date=eff_date,
                    version=ver,
                )
            )

        db.commit()
        print(f"Seeded {len(rates)} exchange rates.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
