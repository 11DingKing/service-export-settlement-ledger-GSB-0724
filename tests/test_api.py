import pytest
from datetime import date


def test_health_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_create_contract_api(client):
    resp = client.post(
        "/api/contracts",
        json={
            "contract_number": "API-CTR-001",
            "customer_name": "API Test Corp",
            "contract_date": "2026-01-15",
            "currency": "USD",
            "line_items": [
                {
                    "line_type": "equipment",
                    "description": "Server",
                    "unit_price": "50000",
                    "quantity": "1",
                }
            ],
            "milestones": [
                {
                    "name": "Delivery",
                    "due_date": "2026-03-01",
                    "amount": "50000",
                    "billing_percentage": "100",
                }
            ],
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["contract_number"] == "API-CTR-001"
    assert data["total_amount"] == "50000.000000"
    return data["id"]


def test_activate_contract_api(client):
    cid = test_create_contract_api(client)
    resp = client.post(f"/api/contracts/{cid}/activate")
    assert resp.status_code == 200
    assert resp.json()["status"] == "active"


def test_create_exchange_rate_api(client):
    resp = client.post(
        "/api/exchange-rates",
        json={
            "from_currency": "GBP",
            "to_currency": "USD",
            "rate": "1.270000",
            "effective_date": "2026-01-01",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["from_currency"] == "GBP"
    assert data["version"] == 1


def test_lookup_exchange_rate_api(client):
    client.post(
        "/api/exchange-rates",
        json={
            "from_currency": "GBP",
            "to_currency": "USD",
            "rate": "1.270000",
            "effective_date": "2026-01-01",
        },
    )
    resp = client.get(
        "/api/exchange-rates/lookup",
        params={"from_currency": "USD", "to_currency": "CNY", "business_date": "2026-06-15"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["rate"] == "7.240000"


def test_full_e2e_api_flow(client):
    resp = client.post(
        "/api/contracts",
        json={
            "contract_number": "API-FLOW-001",
            "customer_name": "E2E API Customer",
            "contract_date": "2026-01-15",
            "currency": "USD",
            "line_items": [
                {
                    "line_type": "equipment",
                    "description": "Hardware Package",
                    "unit_price": "100000",
                    "quantity": "1",
                }
            ],
            "milestones": [
                {
                    "name": "Phase 1",
                    "due_date": "2026-03-01",
                    "amount": "60000",
                    "billing_percentage": "60",
                },
                {
                    "name": "Phase 2",
                    "due_date": "2026-06-01",
                    "amount": "40000",
                    "billing_percentage": "40",
                },
            ],
        },
    )
    assert resp.status_code == 201
    contract_id = resp.json()["id"]
    ms_ids = [m["id"] for m in resp.json()["milestones"]]

    client.post(f"/api/contracts/{contract_id}/activate")

    client.post(
        f"/api/milestones/{ms_ids[0]}/achieve",
        json={"achieved_date": "2026-03-15"},
    )

    resp = client.post(
        "/api/invoices/from-milestones",
        json={
            "milestone_ids": [ms_ids[0]],
            "invoice_date": "2026-03-20",
            "due_date": "2026-04-20",
            "currency": "USD",
        },
    )
    assert resp.status_code == 201
    inv_id = resp.json()["id"]
    inv_number = resp.json()["invoice_number"]

    resp = client.post(f"/api/invoices/{inv_id}/issue")
    assert resp.status_code == 200
    assert resp.json()["status"] == "issued"

    resp = client.post(
        "/api/payments",
        json={
            "external_transaction_id": "API-TXN-001",
            "contract_id": contract_id,
            "payment_date": "2026-04-10",
            "currency": "USD",
            "amount": resp.json()["total_amount"],
            "payer": "E2E API Customer",
            "invoice_ids": [inv_id],
        },
    )
    assert resp.status_code == 201
    assert resp.json()["payment_number"].startswith("PMT-")

    resp = client.get(f"/api/invoices/{inv_id}")
    assert resp.json()["status"] == "settled"

    resp = client.get("/api/trial-balance")
    assert resp.status_code == 200
    tb = resp.json()
    total = [r for r in tb if r["account_code"] == "TOTAL"][0]
    assert total["total_debit"] == total["total_credit"]

    resp = client.get("/api/ar-aging")
    assert resp.status_code == 200
    assert "buckets" in resp.json()
