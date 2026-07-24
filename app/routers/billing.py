from fastapi import APIRouter

router = APIRouter(prefix="/api/billing", tags=["billing"])


@router.get("/health")
def billing_health():
    return {"status": "ok", "message": "Billing service operational"}
