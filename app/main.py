from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers import (
    aging,
    billing,
    contracts,
    exchange_rates,
    invoices,
    milestones,
    payments,
    refunds,
    trial_balance,
    write_offs,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(
    title="Service Export Settlement Ledger",
    description="Settlement backend for overseas service contracts with multi-currency, double-entry accounting",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(contracts.router)
app.include_router(milestones.router)
app.include_router(invoices.router)
app.include_router(payments.router)
app.include_router(refunds.router)
app.include_router(write_offs.router)
app.include_router(exchange_rates.router)
app.include_router(trial_balance.router)
app.include_router(aging.router)
app.include_router(billing.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "settlement-ledger"}
