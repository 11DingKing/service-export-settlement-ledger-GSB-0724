from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.invoice import (
    InvoiceCreateCustom,
    InvoiceCreateFromMilestone,
    InvoiceCreateFromUsage,
    InvoiceResponse,
)
from app.services.invoice_service import (
    InvalidInvoiceStatusError,
    create_invoice_custom,
    create_invoice_from_milestones,
    create_invoice_from_usage,
    get_invoice,
    issue_invoice,
    list_invoices,
    void_invoice,
)

router = APIRouter(prefix="/api/invoices", tags=["invoices"])


@router.post("/from-milestones", response_model=InvoiceResponse, status_code=201)
def create_invoice_from_milestones_endpoint(
    data: InvoiceCreateFromMilestone, db: Session = Depends(get_db)
):
    try:
        invoice = create_invoice_from_milestones(db, data)
        db.commit()
        return invoice
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/from-usage", response_model=InvoiceResponse, status_code=201)
def create_invoice_from_usage_endpoint(
    data: InvoiceCreateFromUsage, db: Session = Depends(get_db)
):
    try:
        invoice = create_invoice_from_usage(db, data)
        db.commit()
        return invoice
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/custom", response_model=InvoiceResponse, status_code=201)
def create_invoice_custom_endpoint(
    data: InvoiceCreateCustom, db: Session = Depends(get_db)
):
    try:
        invoice = create_invoice_custom(db, data)
        db.commit()
        return invoice
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.get("", response_model=list[InvoiceResponse])
def list_invoices_endpoint(
    contract_id: int | None = None, db: Session = Depends(get_db)
):
    return list_invoices(db, contract_id)


@router.get("/{invoice_id}", response_model=InvoiceResponse)
def get_invoice_endpoint(invoice_id: int, db: Session = Depends(get_db)):
    invoice = get_invoice(db, invoice_id)
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


@router.post("/{invoice_id}/issue", response_model=InvoiceResponse)
def issue_invoice_endpoint(invoice_id: int, db: Session = Depends(get_db)):
    try:
        invoice = issue_invoice(db, invoice_id)
        db.commit()
        return invoice
    except (InvalidInvoiceStatusError, ValueError) as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{invoice_id}/void", response_model=InvoiceResponse)
def void_invoice_endpoint(invoice_id: int, db: Session = Depends(get_db)):
    try:
        invoice = void_invoice(db, invoice_id)
        db.commit()
        return invoice
    except (InvalidInvoiceStatusError, ValueError) as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
