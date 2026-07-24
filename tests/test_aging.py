from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from tests.conftest import make_contract, make_charge, make_invoice, require_db


@require_db
def test_aging_buckets_by_due_date(client):
    cid = make_contract(client)
    # invoice due 2026-01-01 -> as_of 2026-06-01 gives ~151 days overdue (over_90)
    lid = make_charge(client, cid, qty=1, price="1000", charge_date="2025-12-01")
    inv = make_invoice(client, cid, [lid], issue_date="2025-12-01", due_date="2026-01-01")
    rpt = client.get("/api/v1/aging", params={
        "as_of": "2026-06-01", "currency": "USD", "contract_id": cid,
    }).json()
    assert rpt["currency"] == "USD"
    by_bucket = {b["bucket"]: b for b in rpt["buckets"]}
    assert D(str(by_bucket["over_90"]["amount"])) == D("1000.00")
    assert by_bucket["over_90"]["count"] == 1
    assert D(str(rpt["total_outstanding"])) == D("1000.00")


@require_db
def test_aging_excludes_settled_and_draft(client):
    cid = make_contract(client)
    lid1 = make_charge(client, cid, qty=1, price="500", charge_date="2026-01-01")
    lid2 = make_charge(client, cid, qty=1, price="700", charge_date="2026-01-02")
    inv1 = make_invoice(client, cid, [lid1], issue_date="2026-01-05", due_date="2026-02-05")
    inv2 = make_invoice(client, cid, [lid2], issue_date="2026-01-06", due_date="2026-02-06")
    # settle inv1; leave inv2 as draft (create but don't issue)
    client.post("/api/v1/payments", json={
        "external_txn_id": "TX", "contract_id": cid,
        "payment_ccy": "USD", "amount": "500", "payment_date": "2026-02-10",
        "allocations": [{"invoice_id": inv1["id"], "amount_invoice_ccy": "500"}],
    })
    # inv2 was created issued already (make_invoice issues by default). Reissue a DRAFT:
    lid3 = make_charge(client, cid, qty=1, price="300", charge_date="2026-01-03")
    client.post("/api/v1/invoices", json={
        "contract_id": cid, "invoice_ccy": "USD",
        "issue_date": "2026-01-07", "due_date": "2026-02-07",
        "charge_line_ids": [lid3], "tax_amount": "0",
    })
    rpt = client.get("/api/v1/aging", params={
        "as_of": "2026-06-01", "currency": "USD",
    }).json()
    # only inv2's 700 should be outstanding (inv1 settled, draft excluded)
    assert D(str(rpt["total_outstanding"])) == D("700.00")


@require_db
def test_aging_cross_currency_conversion(client):
    cid = make_contract(client, ccy="USD")
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid], ccy="EUR")
    # Reporting in USD uses FX at as_of; outstanding 920 EUR, as_of 2026-05-01 uses v2 EUR->USD = 1.06382979
    rpt = client.get("/api/v1/aging", params={
        "as_of": "2026-05-01", "currency": "USD",
    }).json()
    expected = (D("920") * D("1.06382979")).quantize(D("0.01"))
    assert D(str(rpt["total_outstanding"])) == expected
