from __future__ import annotations

from decimal import Decimal as D

import pytest

from tests.conftest import require_db


@require_db
def test_contract_with_milestones_and_completion(client):
    r = client.post("/api/v1/contracts", json={
        "customer_name": "Acme",
        "contract_ccy": "USD",
        "signed_date": "2026-02-01",
        "total_amount": "120000",
        "description": "full pack",
        "milestones": [
            {"name": "M1", "due_date": "2026-03-01", "fixed_amount": "80000"},
            {"name": "M2", "due_date": "2026-06-01", "fixed_amount": "40000"},
        ],
    })
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["contract_ccy"] == "USD"
    assert len(c["milestones"]) == 2
    assert c["status"] == "DRAFT"
    mid = c["milestones"][0]["id"]
    r2 = client.post(f"/api/v1/contracts/milestones/{mid}/complete", json={
        "completed_date": "2026-03-02",
    })
    assert r2.status_code == 200
    assert r2.json()["status"] == "COMPLETED"


@require_db
def test_contract_status_update(client):
    cid = client.post("/api/v1/contracts", json={
        "customer_name": "Acme", "contract_ccy": "GBP",
        "signed_date": "2026-02-01", "total_amount": "50000",
    }).json()["id"]
    r = client.patch(f"/api/v1/contracts/{cid}", json={"status": "ACTIVE"})
    assert r.status_code == 200
    assert r.json()["status"] == "ACTIVE"
