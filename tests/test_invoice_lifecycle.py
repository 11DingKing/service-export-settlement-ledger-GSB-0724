from __future__ import annotations

from decimal import Decimal as D

import pytest

from tests.conftest import make_contract, make_charge, make_invoice, require_db


@require_db
def test_invoice_full_lifecycle_and_status_flow(client):
    cid = make_contract(client, ccy="USD")
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid], ccy="USD", tax="0")
    assert inv["status"] == "ISSUED"
    assert D(str(inv["total_amount"])) == D("1000.00")
    assert D(str(inv["balance"])) == D("1000.00")

    # Pay in full in same currency
    r = client.post("/api/v1/payments", json={
        "external_txn_id": "TX-1", "contract_id": cid,
        "payment_ccy": "USD", "amount": "1000", "payment_date": "2026-03-15",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "1000"}],
    })
    assert r.status_code == 200, r.text
    inv2 = client.get(f"/api/v1/invoices/{inv['id']}").json()
    assert inv2["status"] == "SETTLED"
    assert D(str(inv2["balance"])) == D("0.00")


@require_db
def test_cannot_void_paid_invoice_must_refund_or_reverse(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="500")
    inv = make_invoice(client, cid, [lid])
    client.post("/api/v1/payments", json={
        "external_txn_id": "TX", "contract_id": cid,
        "payment_ccy": "USD", "amount": "500", "payment_date": "2026-03-15",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "500"}],
    })
    inv = client.get(f"/api/v1/invoices/{inv['id']}").json()
    assert inv["status"] == "SETTLED"
    r = client.post(f"/api/v1/invoices/{inv['id']}/void")
    assert r.status_code == 400
    assert "Refund or reverse" in r.json()["detail"] or "void" in r.json()["detail"].lower()


@require_db
def test_void_draft_releases_charge_lines(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="200")
    inv = client.post("/api/v1/invoices", json={
        "contract_id": cid, "invoice_ccy": "USD",
        "issue_date": "2026-03-10", "due_date": "2026-04-10",
        "charge_line_ids": [lid], "tax_amount": "0",
    }).json()
    assert inv["status"] == "DRAFT"
    r = client.post(f"/api/v1/invoices/{inv['id']}/void")
    assert r.status_code == 200
    assert r.json()["status"] == "VOID"
    # charge line released: can be invoiced again
    r2 = client.post("/api/v1/invoices", json={
        "contract_id": cid, "invoice_ccy": "USD",
        "issue_date": "2026-03-11", "due_date": "2026-04-11",
        "charge_line_ids": [lid], "tax_amount": "0",
    })
    assert r2.status_code == 200


@require_db
def test_void_issued_unpaid_creates_contra_not_delete(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="300")
    inv = make_invoice(client, cid, [lid])
    r = client.post(f"/api/v1/invoices/{inv['id']}/void")
    assert r.status_code == 200
    assert r.json()["status"] == "VOID"
    # original INVOICE_ISSUED entry plus contra entry still present
    entries = client.get("/api/v1/journal-entries", params={"event_type": "INVOICE_ISSUED"}).json()
    # two entries: original + contra, both for the same event_id
    same = [e for e in entries if e["event_id"] == inv["id"]]
    assert len(same) == 2


@require_db
def test_illegal_status_transitions(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="100")
    inv = make_invoice(client, cid, [lid])  # ISSUED
    # Cannot issue again
    r = client.post(f"/api/v1/invoices/{inv['id']}/issue", json={
        "issue_date": "2026-03-11", "due_date": "2026-04-11",
    })
    assert r.status_code == 400
    # Pay in full then attempt to issue -> 400 (SETTLED)
    client.post("/api/v1/payments", json={
        "external_txn_id": "TX", "contract_id": cid, "payment_ccy": "USD",
        "amount": "100", "payment_date": "2026-03-15",
        "allocations": [{"invoice_id": inv["id"]}],
    })
    settled = client.get(f"/api/v1/invoices/{inv['id']}").json()
    assert settled["status"] == "SETTLED"
    r2 = client.post(f"/api/v1/invoices/{inv['id']}/issue", json={
        "issue_date": "2026-03-11", "due_date": "2026-04-11",
    })
    assert r2.status_code == 400


@require_db
def test_partial_invoicing_two_invoices_same_charge_line_rejected(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="500")
    make_invoice(client, cid, [lid])
    # Same charge line cannot be invoiced twice
    r = client.post("/api/v1/invoices", json={
        "contract_id": cid, "invoice_ccy": "USD",
        "issue_date": "2026-03-11", "due_date": "2026-04-11",
        "charge_line_ids": [lid], "tax_amount": "0",
    })
    assert r.status_code == 400


@require_db
def test_rounding_difference_recorded(client):
    # Three charge lines of 33.33 USD invoiced in EUR (rate 0.92 USD->EUR).
    # Each line converts to 30.6636 EUR -> rounded 30.66. Rounded sum = 91.98.
    # Sum of unrounded = 91.9908 -> rounded 91.99. Rounding diff = -0.01.
    cid = make_contract(client, ccy="USD")
    lids = [make_charge(client, cid, qty=1, price="33.33", charge_date="2026-03-05")
            for _ in range(3)]
    inv = client.post("/api/v1/invoices", json={
        "contract_id": cid, "invoice_ccy": "EUR",
        "issue_date": "2026-03-10", "due_date": "2026-04-10",
        "charge_line_ids": lids, "tax_amount": "0",
    }).json()
    assert D(str(inv["subtotal"])) == D("91.98")
    assert D(str(inv["rounding_difference"])) == D("-0.01")
    assert D(str(inv["total_amount"])) == D("91.97")
    # Issuing must produce a ROUNDING line in the journal and a balanced entry
    inv = client.post(f"/api/v1/invoices/{inv['id']}/issue", json={
        "issue_date": "2026-03-10", "due_date": "2026-04-10",
    }).json()
    entries = client.get("/api/v1/journal-entries",
                         params={"event_type": "INVOICE_ISSUED",
                                 "contract_id": cid}).json()
    lines = entries[0]["lines"]
    accts = {l["account_code"] for l in lines}
    assert "4999" in accts  # ROUNDING account present
    dr = sum(D(str(l["debit_func"])) for l in lines)
    cr = sum(D(str(l["credit_func"])) for l in lines)
    assert dr == cr
