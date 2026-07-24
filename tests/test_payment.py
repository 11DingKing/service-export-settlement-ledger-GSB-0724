from __future__ import annotations

from decimal import Decimal as D

import pytest

from tests.conftest import make_contract, make_charge, make_invoice, require_db


@require_db
def test_partial_payment_then_settle(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    # partial payment 300
    r = client.post("/api/v1/payments", json={
        "external_txn_id": "TX-1", "contract_id": cid,
        "payment_ccy": "USD", "amount": "300", "payment_date": "2026-03-15",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "300"}],
    })
    assert r.status_code == 200, r.text
    inv = client.get(f"/api/v1/invoices/{inv['id']}").json()
    assert inv["status"] == "PARTIAL"
    assert D(str(inv["paid_amount"])) == D("300.00")
    assert D(str(inv["balance"])) == D("700.00")
    # second payment settles
    r = client.post("/api/v1/payments", json={
        "external_txn_id": "TX-2", "contract_id": cid,
        "payment_ccy": "USD", "amount": "700", "payment_date": "2026-03-20",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "700"}],
    })
    assert r.status_code == 200
    inv = client.get(f"/api/v1/invoices/{inv['id']}").json()
    assert inv["status"] == "SETTLED"
    assert D(str(inv["balance"])) == D("0.00")


@require_db
def test_duplicate_external_txn_idempotent(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="500")
    inv = make_invoice(client, cid, [lid])
    payload = {
        "external_txn_id": "DUP-1", "contract_id": cid,
        "payment_ccy": "USD", "amount": "500", "payment_date": "2026-03-15",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "500"}],
    }
    r1 = client.post("/api/v1/payments", json=payload)
    r2 = client.post("/api/v1/payments", json=payload)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["id"] == r2.json()["id"]
    # invoice still settled once, AR credited exactly once
    inv = client.get(f"/api/v1/invoices/{inv['id']}").json()
    assert inv["status"] == "SETTLED"
    assert D(str(inv["paid_amount"])) == D("500.00")


@require_db
def test_cross_currency_payment_records_fx_version_and_gain_loss(client):
    # Contract USD, invoice EUR, payment CNY.
    cid = make_contract(client, ccy="USD")
    # 1000 USD net -> invoice EUR at v1 rate 0.92 = 920 EUR
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid], ccy="EUR")
    assert D(str(inv["total_amount"])) == D("920.00")
    # Pay 920 EUR worth in CNY: seeded CNY->EUR = 0.12867 (1 CNY = 0.12867 EUR);
    # 920 / 0.12867 = 7150.0738 -> 7150.07 CNY.
    r = client.post("/api/v1/payments", json={
        "external_txn_id": "CNY-1", "contract_id": cid,
        "payment_ccy": "CNY", "amount": "7150.07", "payment_date": "2026-03-15",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "920"}],
    })
    assert r.status_code == 200, r.text
    pay = r.json()
    assert pay["fx_version_used"] is not None
    alloc = pay["allocations"][0]
    assert D(str(alloc["amount_invoice_ccy"])) == D("920.00")
    # journal entry must be functionally balanced and include FX_GAIN_LOSS
    entries = client.get("/api/v1/journal-entries",
                         params={"event_type": "PAYMENT_RECEIVED",
                                 "contract_id": cid}).json()
    assert len(entries) == 1
    lines = entries[0]["lines"]
    dr_f = sum(D(str(l["debit_func"])) for l in lines)
    cr_f = sum(D(str(l["credit_func"])) for l in lines)
    assert dr_f == cr_f
    accts = {l["account_code"] for l in lines}
    assert "4900" in accts  # FX_GAIN_LOSS must appear due to cross-currency


@require_db
def test_auto_fifo_allocation_across_invoices(client):
    cid = make_contract(client)
    lid1 = make_charge(client, cid, qty=1, price="300", charge_date="2026-03-01")
    lid2 = make_charge(client, cid, qty=1, price="500", charge_date="2026-03-02")
    inv1 = make_invoice(client, cid, [lid1], issue_date="2026-03-05", due_date="2026-04-05")
    inv2 = make_invoice(client, cid, [lid2], issue_date="2026-03-06", due_date="2026-04-06")
    # Pay 600 USD with no allocations: FIFO should fill inv1 (300) and 300 of inv2
    r = client.post("/api/v1/payments", json={
        "external_txn_id": "FIFO-1", "contract_id": cid,
        "payment_ccy": "USD", "amount": "600", "payment_date": "2026-03-10",
        "allocations": [],
    })
    assert r.status_code == 200, r.text
    pay = r.json()
    allocs = sorted(pay["allocations"], key=lambda a: a["invoice_id"])
    assert len(allocs) == 2
    assert D(str(allocs[0]["amount_invoice_ccy"])) == D("300.00")
    assert D(str(allocs[1]["amount_invoice_ccy"])) == D("300.00")
    inv1 = client.get(f"/api/v1/invoices/{inv1['id']}").json()
    inv2 = client.get(f"/api/v1/invoices/{inv2['id']}").json()
    assert inv1["status"] == "SETTLED"
    assert inv2["status"] == "PARTIAL"


@require_db
def test_overpayment_creates_unapplied_cash(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="100")
    inv = make_invoice(client, cid, [lid])
    r = client.post("/api/v1/payments", json={
        "external_txn_id": "OVER-1", "contract_id": cid,
        "payment_ccy": "USD", "amount": "150", "payment_date": "2026-03-10",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "100"}],
    })
    assert r.status_code == 200, r.text
    entries = client.get("/api/v1/journal-entries",
                         params={"event_type": "PAYMENT_RECEIVED",
                                 "contract_id": cid}).json()
    accts = {l["account_code"] for l in entries[0]["lines"]}
    assert "2200" in accts  # UNAPPLIED_CASH


@require_db
def test_allocation_exceeding_outstanding_rejected(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="100")
    inv = make_invoice(client, cid, [lid])
    r = client.post("/api/v1/payments", json={
        "external_txn_id": "OVER-2", "contract_id": cid,
        "payment_ccy": "USD", "amount": "200", "payment_date": "2026-03-10",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "150"}],
    })
    assert r.status_code == 400
    assert "exceeds outstanding" in r.json()["detail"]
