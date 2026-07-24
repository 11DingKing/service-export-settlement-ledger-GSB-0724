#!/usr/bin/env bash
# End-to-end acceptance script: drive the settlement backend from contract
# signing through to a fully settled invoice, printing the ledger state.
#
# Usage:
#   ./scripts/acceptance.sh                 # against http://localhost:8000
#   BASE_URL=http://host:8000 ./scripts/acceptance.sh
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"

# jq is optional; fall back to python for pretty-printing / extraction.
extract() {  # extract <json> <python-path e.g. ['id']>
  python3 -c "import sys, json; d=json.load(sys.stdin); print(d$1)"
}
show() { python3 -m json.tool; }

echo "== Using API at ${BASE_URL} =="

echo; echo "1) Create contract with tiered discounts"
CONTRACT=$(curl -s -X POST "${BASE_URL}/contracts" -H 'Content-Type: application/json' -d '{
  "code": "ACC-'"$(date +%s)"'",
  "customer": "Overseas Customer Ltd",
  "currency": "USD",
  "discount_tiers": [{"threshold": "50000", "rate": "0.05"}, {"threshold": "100000", "rate": "0.10"}],
  "signed_date": "2026-01-15"
}')
echo "$CONTRACT" | show
CID=$(echo "$CONTRACT" | extract "['id']")

echo; echo "2) Add a delivery milestone (10% SLA penalty)"
MS=$(curl -s -X POST "${BASE_URL}/contracts/${CID}/milestones" -H 'Content-Type: application/json' -d '{
  "name": "Device delivery", "sequence": 1, "amount": "120000",
  "sla_penalty_rate": "0.10", "due_date": "2026-03-01"
}')
echo "$MS" | show
MID=$(echo "$MS" | extract "['id']")

echo; echo "3) Maintain an FX rate USD->EUR"
curl -s -X POST "${BASE_URL}/exchange-rates" -H 'Content-Type: application/json' -d '{
  "base_currency": "USD", "quote_currency": "EUR", "rate": "0.90",
  "effective_date": "2026-01-01", "version": 1
}' | show

echo; echo "4) Create draft invoice (USD contract billed in EUR)"
INV=$(curl -s -X POST "${BASE_URL}/invoices" -H 'Content-Type: application/json' -d '{
  "contract_id": '"${CID}"',
  "invoice_currency": "EUR",
  "business_date": "2026-03-01",
  "milestone_id": '"${MID}"',
  "lines": [{"line_type": "device", "description": "Edge device", "quantity": "1", "unit_price": "120000"}]
}')
echo "$INV" | show
IID=$(echo "$INV" | extract "['id']")

echo; echo "5) Issue the invoice"
curl -s -X POST "${BASE_URL}/invoices/${IID}/issue" | show

echo; echo "6) Partial payment 40000 EUR (submitted twice -> idempotent)"
curl -s -X POST "${BASE_URL}/payments" -H 'Content-Type: application/json' -d '{
  "external_ref": "TX-ACC-1", "invoice_id": '"${IID}"', "amount": "40000",
  "currency": "EUR", "business_date": "2026-03-05"}' | show
echo "   -- resubmit same external_ref --"
curl -s -X POST "${BASE_URL}/payments" -H 'Content-Type: application/json' -d '{
  "external_ref": "TX-ACC-1", "invoice_id": '"${IID}"', "amount": "40000",
  "currency": "EUR", "business_date": "2026-03-05"}' | show

echo; echo "7) Settle the remaining balance"
curl -s -X POST "${BASE_URL}/payments" -H 'Content-Type: application/json' -d '{
  "external_ref": "TX-ACC-2", "invoice_id": '"${IID}"', "amount": "47480",
  "currency": "EUR", "business_date": "2026-03-10"}' | show

echo; echo "8) Final invoice state (expect settled, outstanding 0.00)"
curl -s "${BASE_URL}/invoices/${IID}" | show

echo; echo "9) Trial balance (expect balanced: true)"
curl -s "${BASE_URL}/trial-balance" | show

echo; echo "10) AR aging as of 2026-04-01"
curl -s "${BASE_URL}/aging?as_of=2026-04-01" | show

echo; echo "== Acceptance flow complete =="
