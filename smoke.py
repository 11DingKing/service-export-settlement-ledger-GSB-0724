from __future__ import annotations
import json
from decimal import Decimal
import httpx

BASE = "http://127.0.0.1:8000/api/v1"


def D(x):
    return Decimal(str(x))


def show(label, r):
    print(f"--- {label}: {r.status_code}")
    try:
        print(json.dumps(r.json(), indent=2, default=str))
    except Exception:
        print(r.text)
    print()
    return r


def main():
    c = httpx.Client(base_url=BASE, timeout=10)
    show("health", c.get("http://127.0.0.1:8000/health"))

    r = show("create contract USD", c.post("/contracts", json={
        "customer_name": "Acme Overseas",
        "contract_ccy": "USD",
        "signed_date": "2026-02-01",
        "total_amount": "185480",
        "description": "Full service pack",
        "milestones": [
            {"name": "M1 Delivery", "due_date": "2026-03-01", "fixed_amount": "74480"},
            {"name": "M2 Ops", "due_date": "2026-06-01", "fixed_amount": "111000"},
        ],
    }))
    cid = r.json()["id"]

    # Equipment: 10 * 8000 = 80000; 5% disc = 4000; 2% penalty on 76000 = 1520; net = 74480 USD
    r = show("charge equipment (5% disc, 2% penalty)", c.post(f"/billing/contracts/{cid}/charges", json={
        "charge_type": "EQUIPMENT",
        "billing_mode": "FIXED_PREPAYMENT",
        "description": "Server hardware",
        "quantity": 10, "unit_price": "8000",
        "discount_pct": "5", "sla_penalty_pct": "2",
        "charge_date": "2026-03-05",
    }))
    eq_id = r.json()["id"]

    # Ops: 1200 * 100 = 120000 gross; tiered disc = 9000; net = 111000 USD
    r = show("charge ops support (tiered discount)", c.post(f"/billing/contracts/{cid}/charges", json={
        "charge_type": "OPS_SUPPORT",
        "billing_mode": "TIERED_DISCOUNT",
        "description": "Ops support hours",
        "quantity": 1200, "unit_price": "100",
        "tiered_discount_id": 1, "sla_penalty_pct": "0",
        "charge_date": "2026-03-05",
    }))
    ops_id = r.json()["id"]

    # Invoice in EUR: net 185480 USD * 0.92 = 170641.60 EUR
    r = show("create invoice EUR", c.post("/invoices", json={
        "contract_id": cid,
        "invoice_ccy": "EUR",
        "issue_date": "2026-03-10",
        "due_date": "2026-04-10",
        "charge_line_ids": [eq_id, ops_id],
        "tax_amount": "0",
        "memo": "Q1 milestone invoice",
    }))
    inv = r.json()
    iid = inv["id"]
    print("invoice total EUR:", inv["total_amount"], "rounding_diff:", inv["rounding_difference"])

    show("issue invoice", c.post(f"/invoices/{iid}/issue", json={
        "issue_date": "2026-03-10", "due_date": "2026-04-10",
    }))

    # Partial: pay 85000 EUR worth in CNY. 1 CNY = 0.12867 EUR -> need 85000/0.12867 ~ 660605 CNY; pay 700000.
    show("payment in CNY (partial 85000 EUR)", c.post("/payments", json={
        "external_txn_id": "TXN-0001",
        "contract_id": cid,
        "payment_ccy": "CNY",
        "amount": "700000",
        "payment_date": "2026-03-20",
        "allocations": [{"invoice_id": iid, "amount_invoice_ccy": "85000"}],
    }))

    show("invoice after partial payment", c.get(f"/invoices/{iid}"))

    # Duplicate payment idempotency
    show("duplicate payment (idempotent)", c.post("/payments", json={
        "external_txn_id": "TXN-0001",
        "contract_id": cid,
        "payment_ccy": "CNY",
        "amount": "700000",
        "payment_date": "2026-03-20",
        "allocations": [{"invoice_id": iid, "amount_invoice_ccy": "85000"}],
    }))

    # Final USD payment: outstanding ~85641.60 EUR; USD->EUR = 0.92 => 85641.60/0.92 = 93088.70 USD; +100 overpay.
    r = show("get invoice for balance", c.get(f"/invoices/{iid}"))
    bal = D(r.json()["balance"])
    print("outstanding balance EUR:", bal)
    usd_needed = (bal / D("0.92")).quantize(D("0.01"))
    final_amt = (usd_needed + D("100")).quantize(D("0.01"))
    show("payment final in USD (with 100 overpay -> unapplied cash)", c.post("/payments", json={
        "external_txn_id": "TXN-0002",
        "contract_id": cid,
        "payment_ccy": "USD",
        "amount": str(final_amt),
        "payment_date": "2026-04-05",
        "allocations": [{"invoice_id": iid}],
    }))

    show("invoice after settlement (expect SETTLED)", c.get(f"/invoices/{iid}"))
    show("trial balance (functional dr == cr)", c.get("/trial-balance"))
    show("aging (expect no outstanding for this invoice)", c.get("/aging", params={"as_of": "2026-04-15", "currency": "USD"}))

    # Try to void a SETTLED invoice -> must fail
    show("void settled (expect 400, must refund or reverse)", c.post(f"/invoices/{iid}/void"))


if __name__ == "__main__":
    main()
