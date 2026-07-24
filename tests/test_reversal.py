from __future__ import annotations

from decimal import Decimal as D

import pytest

from tests.conftest import make_contract, make_charge, make_invoice, require_db


@require_db
def test_reversal_clears_outstanding_and_records_bad_debt(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    # customer paid 300, 700 becomes bad debt
    client.post("/api/v1/payments", json={
        "external_txn_id": "TX-1", "contract_id": cid,
        "payment_ccy": "USD", "amount": "300", "payment_date": "2026-03-15",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "300"}],
    })
    inv = client.get(f"/api/v1/invoices/{inv['id']}").json()
    assert inv["status"] == "PARTIAL"
    assert D(str(inv["balance"])) == D("700.00")

    r = client.post("/api/v1/reversals", json={
        "invoice_id": inv["id"], "amount": "700",
        "reversal_date": "2026-06-01", "reason": "customer default",
    })
    assert r.status_code == 200, r.text
    inv = client.get(f"/api/v1/invoices/{inv['id']}").json()
    # Reversal credits AR, so paid total (cr - dr) becomes 1000 -> SETTLED
    assert inv["status"] == "SETTLED"
    assert D(str(inv["balance"])) == D("0.00")

    # Bad debt account must carry the 700
    tb = client.get("/api/v1/trial-balance").json()
    bad_debt = next(row for row in tb if row["account_code"] == "4300")
    assert D(str(bad_debt["debit"])) >= D("700.00")


@require_db
def test_reversal_cannot_exceed_outstanding(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    r = client.post("/api/v1/reversals", json={
        "invoice_id": inv["id"], "amount": "1500",
        "reversal_date": "2026-06-01", "reason": "too much",
    })
    assert r.status_code == 400


@require_db
def test_reversal_net_amount_is_balanced(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    client.post("/api/v1/reversals", json={
        "invoice_id": inv["id"], "amount": "1000",
        "reversal_date": "2026-06-01", "reason": "full write-off",
    })
    entries = client.get("/api/v1/journal-entries",
                         params={"event_type": "REVERSAL", "contract_id": cid}).json()
    assert len(entries) == 1
    lines = entries[0]["lines"]
    dr_f = sum(D(str(l["debit_func"])) for l in lines)
    cr_f = sum(D(str(l["credit_func"])) for l in lines)
    assert dr_f == cr_f
    dr_n = sum(D(str(l["debit_native"])) for l in lines)
    cr_n = sum(D(str(l["credit_native"])) for l in lines)
    assert dr_n == cr_n
    bd = next(l for l in lines if l["account_code"] == "4300")
    ar = next(l for l in lines if l["account_code"] == "1100")
    assert D(str(bd["debit_native"])) == D("1000.00")
    assert D(str(ar["credit_native"])) == D("1000.00")


@require_db
def test_reversal_uses_historical_fx_for_cross_currency(client):
    cid = make_contract(client, ccy="USD")
    lid = make_charge(client, cid, qty=1, price="1000")
    # Invoice in EUR (v1 rate 0.92 -> 920 EUR)
    inv = make_invoice(client, cid, [lid], ccy="EUR")
    # Reversal uses invoice historical FX to compute func amount: 920 * (1/0.92) = 1000 USD
    client.post("/api/v1/reversals", json={
        "invoice_id": inv["id"], "amount": "920",
        "reversal_date": "2026-06-01", "reason": "write-off",
    })
    entries = client.get("/api/v1/journal-entries",
                         params={"event_type": "REVERSAL", "contract_id": cid}).json()
    lines = entries[0]["lines"]
    bd = next(l for l in lines if l["account_code"] == "4300")
    # Func amount should be 1000 USD (historical rate), independent of v2 rate
    assert D(str(bd["debit_func"])) == D("1000.00")
