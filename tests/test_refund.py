from __future__ import annotations

from decimal import Decimal as D

import pytest

from tests.conftest import make_contract, make_charge, make_invoice, require_db


def _pay(client, cid, iid, amount_pay, amount_inv=None, txn="TX-1", ccy="USD", date="2026-03-15"):
    payload = {
        "external_txn_id": txn, "contract_id": cid,
        "payment_ccy": ccy, "amount": amount_pay, "payment_date": date,
        "allocations": [] if amount_inv is None else [
            {"invoice_id": iid, "amount_invoice_ccy": amount_inv}
        ],
    }
    r = client.post("/api/v1/payments", json=payload)
    assert r.status_code == 200, r.text
    return r.json()


@require_db
def test_refund_reduces_paid_and_reopens_ar(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    pay = _pay(client, cid, inv["id"], "1000", "1000")
    assert client.get(f"/api/v1/invoices/{inv['id']}").json()["status"] == "SETTLED"

    # Refund 400 (in payment ccy USD)
    r = client.post("/api/v1/refunds", json={
        "payment_id": pay["id"], "amount": "400",
        "refund_date": "2026-04-01", "reason": "partial refund",
    })
    assert r.status_code == 200, r.text
    inv = client.get(f"/api/v1/invoices/{inv['id']}").json()
    # refund reopens AR: paid should be 600 now
    assert D(str(inv["paid_amount"])) == D("600.00")
    assert inv["status"] == "PARTIAL"

    # Refund remaining 600
    r2 = client.post("/api/v1/refunds", json={
        "payment_id": pay["id"], "amount": "600",
        "refund_date": "2026-04-05", "reason": "final refund",
    })
    assert r2.status_code == 200, r2.text
    inv = client.get(f"/api/v1/invoices/{inv['id']}").json()
    assert D(str(inv["paid_amount"])) == D("0.00")
    assert inv["status"] == "ISSUED"


@require_db
def test_refund_cannot_exceed_payment_amount(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    pay = _pay(client, cid, inv["id"], "1000", "1000")
    r = client.post("/api/v1/refunds", json={
        "payment_id": pay["id"], "amount": "1500",
        "refund_date": "2026-04-01", "reason": "too much",
    })
    assert r.status_code == 400
    assert "exceeds" in r.json()["detail"].lower()


@require_db
def test_refund_generates_balanced_entry(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    pay = _pay(client, cid, inv["id"], "1000", "1000")
    client.post("/api/v1/refunds", json={
        "payment_id": pay["id"], "amount": "500",
        "refund_date": "2026-04-01", "reason": "half",
    })
    entries = client.get("/api/v1/journal-entries",
                         params={"event_type": "REFUND", "contract_id": cid}).json()
    assert len(entries) == 1
    lines = entries[0]["lines"]
    dr_f = sum(D(str(l["debit_func"])) for l in lines)
    cr_f = sum(D(str(l["credit_func"])) for l in lines)
    assert dr_f == cr_f
    dr_n = sum(D(str(l["debit_native"])) for l in lines)
    cr_n = sum(D(str(l["credit_native"])) for l in lines)
    assert dr_n == cr_n  # single ccy (USD) refund must balance natively too
