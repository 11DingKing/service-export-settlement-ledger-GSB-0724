"""FastAPI application entrypoint."""
from __future__ import annotations

from fastapi import FastAPI

from app.config import get_settings
from app.routers import billing, contracts, invoices, payments, reports

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Settlement backend for cross-border service delivery contracts.",
)

app.include_router(contracts.router)
app.include_router(billing.router)
app.include_router(invoices.router)
app.include_router(payments.router)
app.include_router(reports.router)


@app.get("/health", tags=["health"])
def health() -> dict:
    return {"status": "ok"}
