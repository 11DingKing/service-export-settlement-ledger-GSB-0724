from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest

from tests.conftest import require_db


@require_db
def test_fx_version_selected_by_business_date(client):
    # Seed v1 effective 2026-01-01 has USD->EUR = 0.92; v2 effective 2026-04-01 has 0.94.
    r = client.get("/api/v1/fx/rate", params={
        "from_ccy": "USD", "to_ccy": "EUR", "business_date": "2026-02-15",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rate"] == pytest.approx(float(D("0.92")), abs=1e-6)
    v1 = body["fx_version_id"]

    r = client.get("/api/v1/fx/rate", params={
        "from_ccy": "USD", "to_ccy": "EUR", "business_date": "2026-05-01",
    })
    body = r.json()
    assert body["rate"] == pytest.approx(float(D("0.94")), abs=1e-6)
    assert body["fx_version_id"] != v1


@require_db
def test_fx_inverse_and_triangulation(client):
    # v1 has EUR->USD = 1.08695652 and USD->CNY = 7.15; EUR->CNY seeded as 7.7717
    r = client.get("/api/v1/fx/rate", params={
        "from_ccy": "CNY", "to_ccy": "USD", "business_date": "2026-02-15",
    })
    assert r.status_code == 200
    body = r.json()
    # Inverse of USD->CNY 7.15
    assert float(body["rate"]) == pytest.approx(float(D("1") / D("7.15")), rel=1e-5)


@require_db
def test_invoice_records_fx_version_used(client):
    cid = client.post("/api/v1/contracts", json={
        "customer_name": "X", "contract_ccy": "USD", "signed_date": "2026-02-01",
        "total_amount": "1000", "description": "",
    }).json()["id"]
    lid = client.post(f"/api/v1/billing/contracts/{cid}/charges", json={
        "charge_type": "EQUIPMENT", "billing_mode": "FIXED_PREPAYMENT",
        "quantity": 1, "unit_price": "1000", "discount_pct": "0",
        "sla_penalty_pct": "0", "charge_date": "2026-03-05",
    }).json()["id"]
    r = client.post("/api/v1/invoices", json={
        "contract_id": cid, "invoice_ccy": "EUR",
        "issue_date": "2026-03-10", "due_date": "2026-04-10",
        "charge_line_ids": [lid], "tax_amount": "0", "memo": "",
    })
    assert r.status_code == 200
    inv = r.json()
    # Invoice issued in March uses v1 (USD->EUR 0.92). Total = 1000 * 0.92 = 920.00 EUR.
    assert inv["fx_version_used"] is not None
    assert D(str(inv["total_amount"])) == D("920.00")

    # Second invoice in May uses v2 (USD->EUR 0.94)
    lid2 = client.post(f"/api/v1/billing/contracts/{cid}/charges", json={
        "charge_type": "TRAINING", "billing_mode": "FIXED_PREPAYMENT",
        "quantity": 1, "unit_price": "1000", "charge_date": "2026-05-05",
    }).json()["id"]
    r2 = client.post("/api/v1/invoices", json={
        "contract_id": cid, "invoice_ccy": "EUR",
        "issue_date": "2026-05-10", "due_date": "2026-06-10",
        "charge_line_ids": [lid2], "tax_amount": "0",
    })
    assert D(str(r2.json()["total_amount"])) == D("940.00")
    assert r2.json()["fx_version_used"] != inv["fx_version_used"]
