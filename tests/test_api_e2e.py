"""End-to-end API flow: sign -> milestones -> rates -> invoice -> pay -> reports."""
import datetime as dt


def _json(resp):
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def test_full_sign_to_settlement_flow(client):
    # 1. Create contract with tiered discounts.
    contract = _json(client.post("/contracts", json={
        "code": "EXP-TEST-1",
        "customer": "Overseas Co",
        "currency": "USD",
        "discount_tiers": [{"threshold": "50000", "rate": "0.05"},
                           {"threshold": "100000", "rate": "0.10"}],
        "signed_date": "2026-01-15",
    }))
    cid = contract["id"]

    # 2. Add a milestone with an SLA penalty rate.
    milestone = _json(client.post(f"/contracts/{cid}/milestones", json={
        "name": "Delivery", "sequence": 1, "amount": "120000",
        "sla_penalty_rate": "0.10", "due_date": "2026-03-01",
    }))

    # 3. Maintain an FX rate (invoice in EUR).
    _json(client.post("/exchange-rates", json={
        "base_currency": "USD", "quote_currency": "EUR", "rate": "0.90",
        "effective_date": "2026-01-01", "version": 1,
    }))

    # 4. Create a draft invoice (USD contract -> EUR invoice).
    invoice = _json(client.post("/invoices", json={
        "contract_id": cid,
        "invoice_currency": "EUR",
        "business_date": "2026-03-01",
        "milestone_id": milestone["id"],
        "lines": [{"line_type": "device", "description": "Device",
                   "quantity": "1", "unit_price": "120000"}],
    }))
    assert invoice["status"] == "draft"
    assert invoice["fx_version"] == 1
    # gross 120000 * 0.90 = 108000 EUR; 10% discount, then 10% penalty.
    assert invoice["net_amount"] == "87480.00"

    # 5. Issue it.
    issued = _json(client.post(f"/invoices/{invoice['id']}/issue"))
    assert issued["status"] == "issued"
    assert issued["outstanding"] == "87480.00"

    # 6. Partial payment (idempotent).
    r1 = _json(client.post("/payments", json={
        "external_ref": "TX-100", "invoice_id": invoice["id"],
        "amount": "40000", "currency": "EUR", "business_date": "2026-03-05",
    }))
    assert r1["created"] is True
    # Duplicate submission -> not created again.
    r2 = _json(client.post("/payments", json={
        "external_ref": "TX-100", "invoice_id": invoice["id"],
        "amount": "40000", "currency": "EUR", "business_date": "2026-03-05",
    }))
    assert r2["created"] is False

    inv_now = _json(client.get(f"/invoices/{invoice['id']}"))
    assert inv_now["status"] == "partially_paid"
    assert inv_now["outstanding"] == "47480.00"

    # 7. Settle the rest.
    _json(client.post("/payments", json={
        "external_ref": "TX-101", "invoice_id": invoice["id"],
        "amount": "47480", "currency": "EUR", "business_date": "2026-03-10",
    }))
    inv_settled = _json(client.get(f"/invoices/{invoice['id']}"))
    assert inv_settled["status"] == "settled"
    assert inv_settled["outstanding"] == "0.00"

    # 8. Trial balance is balanced.
    tb = _json(client.get("/trial-balance"))
    assert tb["balanced"]["balanced"] is True

    # 9. Aging report has no outstanding for this settled invoice.
    aging = _json(client.get("/aging?as_of=2026-04-01"))
    assert "EUR" not in aging["by_currency"] or aging["by_currency"]["EUR"]["total"] == "0.00"


def test_illegal_void_after_payment_returns_409(client):
    contract = _json(client.post("/contracts", json={
        "code": "EXP-TEST-2", "customer": "C", "currency": "USD", "discount_tiers": [],
    }))
    invoice = _json(client.post("/invoices", json={
        "contract_id": contract["id"], "invoice_currency": "USD",
        "business_date": "2026-03-01",
        "lines": [{"line_type": "license", "description": "L",
                   "quantity": "1", "unit_price": "1000"}],
    }))
    _json(client.post(f"/invoices/{invoice['id']}/issue"))
    _json(client.post("/payments", json={
        "external_ref": "PX", "invoice_id": invoice["id"], "amount": "500",
        "currency": "USD", "business_date": "2026-03-02"}))
    resp = client.post(f"/invoices/{invoice['id']}/void")
    assert resp.status_code == 409


def test_overpayment_rejected_409(client):
    contract = _json(client.post("/contracts", json={
        "code": "EXP-TEST-3", "customer": "C", "currency": "USD", "discount_tiers": []}))
    invoice = _json(client.post("/invoices", json={
        "contract_id": contract["id"], "invoice_currency": "USD",
        "business_date": "2026-03-01",
        "lines": [{"line_type": "device", "description": "D",
                   "quantity": "1", "unit_price": "1000"}]}))
    _json(client.post(f"/invoices/{invoice['id']}/issue"))
    resp = client.post("/payments", json={
        "external_ref": "OVER", "invoice_id": invoice["id"], "amount": "1500",
        "currency": "USD", "business_date": "2026-03-02"})
    assert resp.status_code == 409
