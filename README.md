# Service Export Settlement Ledger

A backend-only settlement system for cross-border service-delivery contracts
(devices, software licences, training, operations and localization). It handles
contracts and multiple delivery milestones, prepayments, usage-based billing,
tiered discounts, SLA penalties, partial invoicing, instalment collection,
refunds and multi-currency settlement — on a double-entry ledger where balances
are always **derived from immutable journal entries**, never mutated in place.

Built with **Python 3.12, FastAPI, PostgreSQL 16 and Docker Compose**. No
external payment or FX provider is required — exchange rates are maintained
in-database and selected by business date with the version recorded on every
document.

## Design guarantees

| Requirement | How it is met |
|---|---|
| No floating point for money | All amounts flow through `app/services/money.py`, which rejects `float` inputs and quantizes with `ROUND_HALF_UP` at a per-currency scale. Columns use a precise decimal type (`NUMERIC` on Postgres, exact text on SQLite for tests). |
| Contract / invoice / payment currencies may differ | FX conversion (`app/services/fx.py`) picks the latest maintained rate with `effective_date <= business_date` (highest `version` on ties) and records the `fx_rate` + `fx_version` used. Reverse pairs are inverted. |
| Round per line, then sum; record the residual | `app/services/billing.py` rounds each converted line independently, sums the rounded lines, and stores `rounding_residual` separately; issuing posts the residual to an `fx_rounding` account so the entry still balances. |
| Discount before penalty | The tiered discount applies to gross first; the SLA penalty applies to the already-discounted base. Covered by `tests/test_billing.py`. |
| Invoice lifecycle draft → issued → partially_paid → settled → void | Enforced by a state machine in `app/services/invoice.py`. A paid invoice cannot be voided — only refunded or written off. |
| Idempotent payments | `external_ref` is unique; a duplicate submission returns the existing payment without a second posting (DB unique constraint backs the race). |
| Concurrent settlement never overshoots | Payments take a row lock (`SELECT … FOR UPDATE` on Postgres) and re-read the outstanding balance from the ledger before applying. |
| Immutable, balanced double-entry | `app/services/ledger.py` posts entries only when debits == credits; balances (receivable, paid, trial balance, aging) are computed by aggregating `journal_lines`. |

## Chart of accounts

`accounts_receivable`, `cash`, `revenue`, `discount` (contra), `sla_penalty`
(contra), `contract_liability` (prepayments), `fx_rounding` (residual sink).

## One-command startup

```bash
docker compose up --build
```

This starts PostgreSQL 16, waits for it to be healthy, runs Alembic migrations,
seeds demo data, and serves the API at <http://localhost:8000>
(OpenAPI docs at <http://localhost:8000/docs>).

## Acceptance script (sign → settlement)

With the stack running:

```bash
./scripts/acceptance.sh
# or against a remote host:
BASE_URL=http://localhost:8000 ./scripts/acceptance.sh
```

It creates a contract and milestone, maintains an FX rate, drafts and issues an
invoice billed in a different currency, takes a partial payment (submitted twice
to demonstrate idempotency), settles the remainder, then prints the settled
invoice, the (balanced) trial balance, and the AR aging report.

## API surface

| Area | Endpoints |
|---|---|
| Contracts & milestones | `POST/GET /contracts`, `GET /contracts/{id}`, `POST/GET /contracts/{id}/milestones`, `PATCH /contracts/milestones/{id}` |
| Exchange rates | `POST/GET /exchange-rates` |
| Usage & billing | `POST/GET /usage`, `POST /billing/preview` |
| Invoices | `POST /invoices`, `POST /invoices/{id}/issue`, `POST /invoices/{id}/void`, `GET /invoices`, `GET /invoices/{id}` |
| Payments | `POST/GET /payments` (supports prepayments) |
| Refunds & reversals | `POST/GET /refunds`, `POST/GET /write-offs` |
| Reports | `GET /trial-balance`, `GET /aging` |

## Local development (without Docker)

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # point DATABASE_URL at your Postgres
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload
```

## Tests

```bash
pytest
```

The suite runs on an isolated SQLite database (with exact-decimal columns), so
no Postgres is needed. It covers discount/penalty ordering, FX version
selection, per-line rounding and residual, duplicate-payment idempotency,
concurrent settlement, illegal state transitions and write-off net amounts.

## Project layout

```
app/
  config.py            settings
  database.py          engine / session / declarative base
  main.py              FastAPI app + router wiring
  schemas.py           Pydantic request/response models
  models/              ORM tables, enums, precise-decimal types
  services/            money, fx, billing, ledger, invoice, payment, aging
  routers/             contracts, billing, invoices, payments, reports
  seed.py              demo data
alembic/               migration environment + initial migration
scripts/               entrypoint.sh, acceptance.sh
tests/                 pytest suite
```
