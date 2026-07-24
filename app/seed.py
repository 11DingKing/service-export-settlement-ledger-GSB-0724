from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.database import SessionLocal
from app.models import FxVersion, FxRate, TieredDiscount, DiscountTier


def seed():
    db = SessionLocal()
    try:
        # FX versions -------------------------------------------------------
        if db.scalar(select(FxVersion).where(FxVersion.version == 1)) is None:
            v1 = FxVersion(version=1, effective_date=date(2026, 1, 1),
                           note="Seed rate pack v1 (Q1)")
            v1.rates = [
                FxRate(from_ccy="USD", to_ccy="EUR", rate=Decimal("0.92000000")),
                FxRate(from_ccy="USD", to_ccy="CNY", rate=Decimal("7.15000000")),
                FxRate(from_ccy="USD", to_ccy="GBP", rate=Decimal("0.79000000")),
                FxRate(from_ccy="EUR", to_ccy="USD", rate=Decimal("1.08695652")),
                FxRate(from_ccy="CNY", to_ccy="USD", rate=Decimal("0.13986014")),
                FxRate(from_ccy="GBP", to_ccy="USD", rate=Decimal("1.26582278")),
                FxRate(from_ccy="EUR", to_ccy="CNY", rate=Decimal("7.77170000")),
                FxRate(from_ccy="CNY", to_ccy="EUR", rate=Decimal("0.12867000")),
            ]
            db.add(v1)

        if db.scalar(select(FxVersion).where(FxVersion.version == 2)) is None:
            v2 = FxVersion(version=2, effective_date=date(2026, 4, 1),
                           note="Seed rate pack v2 (Q2)")
            v2.rates = [
                FxRate(from_ccy="USD", to_ccy="EUR", rate=Decimal("0.94000000")),
                FxRate(from_ccy="USD", to_ccy="CNY", rate=Decimal("7.25000000")),
                FxRate(from_ccy="USD", to_ccy="GBP", rate=Decimal("0.80000000")),
                FxRate(from_ccy="EUR", to_ccy="USD", rate=Decimal("1.06382979")),
                FxRate(from_ccy="CNY", to_ccy="USD", rate=Decimal("0.13793103")),
                FxRate(from_ccy="GBP", to_ccy="USD", rate=Decimal("1.25000000")),
                FxRate(from_ccy="EUR", to_ccy="CNY", rate=Decimal("7.71280000")),
                FxRate(from_ccy="CNY", to_ccy="EUR", rate=Decimal("0.12966000")),
            ]
            db.add(v2)

        # Tiered discount templates -----------------------------------------
        if db.scalar(select(TieredDiscount).where(TieredDiscount.name == "STD_VOLUME")) is None:
            td = TieredDiscount(name="STD_VOLUME", description="Standard volume tiered discount")
            td.tiers = [
                DiscountTier(lower_bound=Decimal("0"), upper_bound=Decimal("10000"), discount_pct=Decimal("0")),
                DiscountTier(lower_bound=Decimal("10000"), upper_bound=Decimal("50000"), discount_pct=Decimal("5")),
                DiscountTier(lower_bound=Decimal("50000"), upper_bound=None, discount_pct=Decimal("10")),
            ]
            db.add(td)

        db.commit()
        print("Seed data loaded.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
