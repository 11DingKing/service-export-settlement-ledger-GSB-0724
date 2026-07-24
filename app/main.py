from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.api import (
    fx_router, contract_router, tier_router, billing_router,
    invoice_router, payment_router, refund_router, reversal_router,
    ledger_router,
)

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.auto_migrate:
        from app.database import engine
        from app.models import Base
        Base.metadata.create_all(bind=engine)
    if settings.seed_on_start:
        from app.seed import seed
        seed()
    yield


app = FastAPI(
    title="Service Export Settlement Ledger",
    description="Multi-currency settlement backend for overseas service contracts.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health", tags=["health"])
def health():
    return {"status": "ok", "app": settings.app_name}


app.include_router(fx_router, prefix="/api/v1")
app.include_router(contract_router, prefix="/api/v1")
app.include_router(tier_router, prefix="/api/v1")
app.include_router(billing_router, prefix="/api/v1")
app.include_router(invoice_router, prefix="/api/v1")
app.include_router(payment_router, prefix="/api/v1")
app.include_router(refund_router, prefix="/api/v1")
app.include_router(reversal_router, prefix="/api/v1")
app.include_router(ledger_router, prefix="/api/v1")
