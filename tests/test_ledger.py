from __future__ import annotations

from decimal import Decimal as D

import pytest

from tests.conftest import make_contract, make_charge, make_invoice, require_db


@require_db
def test_journal_entries_always_balanced_functional(client):
    cid = make_contract(client, ccy="USD")
    # multi-currency: contract USD, invoice EUR, payment CNY
    lid1 = make_charge(client, cid, qty=10, price="8000", discount_pct="5", sla_penalty_pct="2")
    lid2 = make_charge(client, cid, charge_type="OPS_SUPPORT", billing_mode="TIERED_DISCOUNT",
                       qty=1200, price="100", tiered_discount_id=1)
    inv = make_invoice(client, cid, [lid1, lid2], ccy="EUR")
    client.post("/api/v1/payments", json={
        "external_txn_id": "P1", "contract_id": cid,
        "payment_ccy": "CNY", "amount": "600000", "payment_date": "2026-03-20",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "70000"}],
    })
    entries = client.get("/api/v1/journal-entries", params={"contract_id": cid}).json()
    assert len(entries) >= 2
    for e in entries:
        dr_f = sum(D(str(l["debit_func"])) for l in e["lines"])
        cr_f = sum(D(str(l["credit_func"])) for l in e["lines"])
        assert dr_f == cr_f, f"entry {e['entry_no']} not balanced dr={dr_f} cr={cr_f}"


@require_db
def test_balances_are_derived_from_journal_not_direct_columns(client):
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    client.post("/api/v1/payments", json={
        "external_txn_id": "TX", "contract_id": cid,
        "payment_ccy": "USD", "amount": "400", "payment_date": "2026-03-15",
        "allocations": [{"invoice_id": inv["id"], "amount_invoice_ccy": "400"}],
    })
    # Summing journal lines for AR/inv/ccy gives paid total
    entries = client.get("/api/v1/journal-entries",
                         params={"event_type": "PAYMENT_RECEIVED",
                                 "contract_id": cid}).json()
    ar_lines = [l for e in entries for l in e["lines"] if l["account_code"] == "1100"]
    paid = sum(D(str(l["credit_native"])) - D(str(l["debit_native"])) for l in ar_lines)
    assert paid == D("400.00")
    inv = client.get(f"/api/v1/invoices/{inv['id']}").json()
    assert D(str(inv["paid_amount"])) == paid


@require_db
def test_trial_balance_total_debits_equal_credits(client):
    cid = make_contract(client)
    lid1 = make_charge(client, cid, qty=1, price="500")
    lid2 = make_charge(client, cid, qty=1, price="700", charge_date="2026-03-06")
    inv1 = make_invoice(client, cid, [lid1], issue_date="2026-03-10", due_date="2026-04-10")
    inv2 = make_invoice(client, cid, [lid2], issue_date="2026-03-11", due_date="2026-04-11")
    client.post("/api/v1/payments", json={
        "external_txn_id": "P1", "contract_id": cid,
        "payment_ccy": "USD", "amount": "900", "payment_date": "2026-03-20",
        "allocations": [
            {"invoice_id": inv1["id"], "amount_invoice_ccy": "500"},
            {"invoice_id": inv2["id"], "amount_invoice_ccy": "400"},
        ],
    })
    client.post("/api/v1/reversals", json={
        "invoice_id": inv2["id"], "amount": "300",
        "reversal_date": "2026-06-01",
    })
    tb = client.get("/api/v1/trial-balance").json()
    total_dr = sum(D(str(r["debit"])) for r in tb)
    total_cr = sum(D(str(r["credit"])) for r in tb)
    assert total_dr == total_cr, f"trial balance not balanced: dr={total_dr} cr={total_cr}"
    # AR net = 0 after settlement/writeoff (500+700 issued, 900 paid + 300 reversed = 1200 credited)
    ar = next(r for r in tb if r["account_code"] == "1100")
    # debits: AR from invoice issues (1200) ; credits: 900 payments + 300 reversal
    assert D(str(ar["debit"])) == D("1200.00")
    assert D(str(ar["credit"])) == D("1200.00")
