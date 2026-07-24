from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.contract import Contract, Milestone, MilestoneStatus, UsageRecord
from app.models.invoice import Invoice, InvoiceLine, InvoiceStatus
from app.schemas.invoice import (
    InvoiceCreateCustom,
    InvoiceCreateFromMilestone,
    InvoiceCreateFromUsage,
    InvoiceLineCreate,
)
from app.services.accounting import record_invoice_issued
from app.services.currency import convert_amount
from app.services.decimal_utils import D, percentage_of, round_money, sum_rounded, ZERO
from app.services.discount import calculate_sla_penalty, calculate_tiered_discount


class InvalidInvoiceStatusError(Exception):
    pass


class InvoiceNotFoundError(Exception):
    pass


def _generate_invoice_number(db: Session, invoice_date: date) -> str:
    count = db.execute(
        select(func.count(Invoice.id)).where(
            func.date_trunc("month", Invoice.invoice_date) == func.date_trunc("month", invoice_date)
        )
    ).scalar() or 0
    return f"INV-{invoice_date.strftime('%Y%m')}-{count + 1:04d}"


def _build_lines_from_milestones(
    db: Session, contract: Contract, milestone_ids: list[int]
) -> list[dict]:
    lines = []
    milestones = db.execute(
        select(Milestone).where(
            Milestone.id.in_(milestone_ids), Milestone.contract_id == contract.id
        )
    ).scalars().all()
    if len(milestones) != len(milestone_ids):
        raise ValueError("One or more milestones not found or not belonging to contract")

    for ms in milestones:
        if ms.status not in (MilestoneStatus.PENDING, MilestoneStatus.ACHIEVED):
            raise ValueError(f"Milestone {ms.id} has invalid status for billing: {ms.status}")
        lines.append(
            {
                "description": f"Milestone: {ms.name}",
                "line_type": "milestone",
                "quantity": D("1"),
                "unit_price": round_money(ms.amount),
                "reference_type": "milestone",
                "reference_id": ms.id,
            }
        )
    return lines


def _build_lines_from_usage(
    db: Session, contract: Contract, usage_ids: list[int]
) -> list[dict]:
    lines = []
    records = db.execute(
        select(UsageRecord).where(
            UsageRecord.id.in_(usage_ids),
            UsageRecord.contract_id == contract.id,
            UsageRecord.billed == False,
        )
    ).scalars().all()
    if len(records) != len(usage_ids):
        raise ValueError("One or more usage records not found, already billed, or not belonging to contract")

    for ur in records:
        lines.append(
            {
                "description": f"Usage: {ur.description}",
                "line_type": "usage",
                "quantity": round_money(ur.quantity),
                "unit_price": round_money(ur.unit_price),
                "reference_type": "usage",
                "reference_id": ur.id,
            }
        )
    return lines


def _create_invoice_with_lines(
    db: Session,
    contract: Contract,
    invoice_date: date,
    due_date: date,
    target_currency: str,
    line_specs: list[dict],
    sla_metrics: dict[str, Decimal] | None,
    notes: str | None,
) -> Invoice:
    target_currency = target_currency.upper()
    invoice_number = _generate_invoice_number(db, invoice_date)

    line_amounts_raw = []
    invoice_lines_data = []

    for spec in line_specs:
        qty = D(spec["quantity"])
        price = D(spec["unit_price"])
        raw_amount = qty * price
        rounded_amount = round_money(raw_amount)
        line_amounts_raw.append(raw_amount)
        invoice_lines_data.append(
            {
                "description": spec["description"],
                "line_type": spec.get("line_type", "custom"),
                "quantity": round_money(qty),
                "unit_price": round_money(price),
                "line_amount": rounded_amount,
                "reference_type": spec.get("reference_type"),
                "reference_id": spec.get("reference_id"),
                "sort_order": spec.get("sort_order", 0),
            }
        )

    subtotal, rounding_diff = sum_rounded(line_amounts_raw)

    discount_amount = calculate_tiered_discount(subtotal, contract.discount_tiers)
    penalty_amount = ZERO
    if sla_metrics:
        penalty_amount = calculate_sla_penalty(subtotal, contract.sla_penalty_rules, sla_metrics)

    net_before_fx = round_money(subtotal - discount_amount - penalty_amount)
    total_with_rounding = round_money(net_before_fx + rounding_diff)

    fx_rate = None
    fx_version = None
    invoice_currency = contract.currency
    total_amount = total_with_rounding

    if target_currency != contract.currency:
        total_invoice_ccy, fx_rate, fx_version = convert_amount(
            db, total_with_rounding, contract.currency, target_currency, invoice_date
        )
        invoice_currency = target_currency
        converted_lines = []
        for ld in invoice_lines_data:
            converted_line_amount = round_money(D(ld["line_amount"]) * fx_rate)
            converted_lines.append({**ld, "line_amount": converted_line_amount})
        invoice_lines_data = converted_lines
        subtotal = round_money(subtotal * fx_rate)
        discount_amount = round_money(discount_amount * fx_rate)
        penalty_amount = round_money(penalty_amount * fx_rate)
        rounding_diff = round_money(rounding_diff * fx_rate)
        total_amount = round_money(total_invoice_ccy)

    for ld in invoice_lines_data:
        ld["discount_amount"] = round_money(
            D(ld["line_amount"]) * discount_amount / subtotal if subtotal != ZERO else ZERO
        )
        ld["penalty_amount"] = round_money(
            D(ld["line_amount"]) * penalty_amount / subtotal if subtotal != ZERO else ZERO
        )
        ld["net_amount"] = round_money(
            D(ld["line_amount"]) - D(ld["discount_amount"]) - D(ld["penalty_amount"])
        )

    invoice = Invoice(
        invoice_number=invoice_number,
        contract_id=contract.id,
        invoice_date=invoice_date,
        due_date=due_date,
        currency=invoice_currency,
        contract_currency=contract.currency,
        status=InvoiceStatus.DRAFT,
        subtotal=round_money(subtotal),
        discount_amount=round_money(discount_amount),
        penalty_amount=round_money(penalty_amount),
        total_amount=round_money(total_amount),
        paid_amount=ZERO,
        refunded_amount=ZERO,
        written_off_amount=ZERO,
        rounding_difference=round_money(rounding_diff),
        exchange_rate=fx_rate,
        exchange_rate_version=fx_version,
        notes=notes,
    )

    for i, ld in enumerate(invoice_lines_data):
        invoice.lines.append(
            InvoiceLine(
                description=ld["description"],
                line_type=ld["line_type"],
                quantity=ld["quantity"],
                unit_price=ld["unit_price"],
                line_amount=ld["line_amount"],
                discount_amount=ld["discount_amount"],
                penalty_amount=ld["penalty_amount"],
                net_amount=ld["net_amount"],
                reference_type=ld.get("reference_type"),
                reference_id=ld.get("reference_id"),
                sort_order=ld.get("sort_order", i),
            )
        )

    db.add(invoice)
    db.flush()
    return invoice


def create_invoice_from_milestones(
    db: Session, data: InvoiceCreateFromMilestone
) -> Invoice:
    first_ms = db.get(Milestone, data.milestone_ids[0])
    if not first_ms:
        raise ValueError("Milestone not found")
    contract = db.get(Contract, first_ms.contract_id)
    if not contract:
        raise ValueError("Contract not found")

    line_specs = _build_lines_from_milestones(db, contract, data.milestone_ids)
    return _create_invoice_with_lines(
        db, contract, data.invoice_date, data.due_date, data.currency,
        line_specs, data.sla_metrics, data.notes
    )


def create_invoice_from_usage(
    db: Session, data: InvoiceCreateFromUsage
) -> Invoice:
    first_ur = db.get(UsageRecord, data.usage_record_ids[0])
    if not first_ur:
        raise ValueError("Usage record not found")
    contract = db.get(Contract, first_ur.contract_id)
    if not contract:
        raise ValueError("Contract not found")

    line_specs = _build_lines_from_usage(db, contract, data.usage_record_ids)
    invoice = _create_invoice_with_lines(
        db, contract, data.invoice_date, data.due_date, data.currency,
        line_specs, data.sla_metrics, data.notes
    )

    for spec in line_specs:
        if spec.get("reference_type") == "usage":
            ur = db.get(UsageRecord, spec["reference_id"])
            if ur:
                ur.billed = True

    db.flush()
    return invoice


def create_invoice_custom(db: Session, data: InvoiceCreateCustom) -> Invoice:
    contract = db.get(Contract, data.contract_id)
    if not contract:
        raise ValueError(f"Contract {data.contract_id} not found")

    line_specs = [
        {
            "description": l.description,
            "line_type": l.line_type,
            "quantity": l.quantity,
            "unit_price": l.unit_price,
            "reference_type": l.reference_type,
            "reference_id": l.reference_id,
            "sort_order": l.sort_order,
        }
        for l in data.lines
    ]
    return _create_invoice_with_lines(
        db, contract, data.invoice_date, data.due_date, data.currency,
        line_specs, data.sla_metrics, data.notes
    )


def issue_invoice(db: Session, invoice_id: int) -> Invoice:
    invoice = db.get(Invoice, invoice_id)
    if not invoice:
        raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
    if invoice.status != InvoiceStatus.DRAFT:
        raise InvalidInvoiceStatusError(
            f"Invoice {invoice_id} is {invoice.status}, can only issue from DRAFT"
        )

    invoice.status = InvoiceStatus.ISSUED

    line_data = []
    for line in invoice.lines:
        line_data.append(
            {
                "description": line.description,
                "line_type": line.line_type,
                "line_amount": line.line_amount,
            }
        )

    record_invoice_issued(
        db,
        invoice_id=invoice.id,
        invoice_number=invoice.invoice_number,
        invoice_date=invoice.invoice_date,
        currency=invoice.currency,
        lines=line_data,
        subtotal=invoice.subtotal,
        discount_amount=invoice.discount_amount,
        penalty_amount=invoice.penalty_amount,
        total_amount=invoice.total_amount,
        rounding_difference=invoice.rounding_difference,
    )

    db.flush()
    return invoice


def void_invoice(db: Session, invoice_id: int) -> Invoice:
    invoice = db.get(Invoice, invoice_id)
    if not invoice:
        raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
    if invoice.status != InvoiceStatus.DRAFT:
        raise InvalidInvoiceStatusError(
            f"Invoice {invoice_id} is {invoice.status}. Only DRAFT invoices can be voided. "
            f"Use refund or write-off for issued/paid invoices."
        )
    invoice.status = InvoiceStatus.VOIDED
    db.flush()
    return invoice


def get_invoice(db: Session, invoice_id: int) -> Invoice | None:
    return db.get(Invoice, invoice_id)


def list_invoices(db: Session, contract_id: int | None = None) -> list[Invoice]:
    stmt = select(Invoice)
    if contract_id:
        stmt = stmt.where(Invoice.contract_id == contract_id)
    return list(db.execute(stmt).scalars().all())
