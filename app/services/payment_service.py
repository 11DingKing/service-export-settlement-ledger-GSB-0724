from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.contract import Contract
from app.models.invoice import Invoice, InvoiceStatus
from app.models.payment import Payment, PaymentApplication
from app.models.refund import Refund
from app.models.writeoff import WriteOff
from app.schemas.payment import PaymentCreate
from app.schemas.refund_writeoff import RefundCreate, WriteOffCreate
from app.services.accounting import record_payment_received, record_refund, record_write_off
from app.services.currency import convert_amount, get_rate
from app.services.decimal_utils import D, round_money, ZERO


class DuplicatePaymentError(Exception):
    pass


class PaymentExceedsUnpaidError(Exception):
    pass


class InvalidPaymentStateError(Exception):
    pass


def _generate_payment_number(db: Session, payment_date: date) -> str:
    count = db.execute(
        select(func.count(Payment.id)).where(
            func.date_trunc("month", Payment.payment_date) == func.date_trunc("month", payment_date)
        )
    ).scalar() or 0
    return f"PMT-{payment_date.strftime('%Y%m')}-{count + 1:04d}"


def _generate_refund_number(db: Session, refund_date: date) -> str:
    count = db.execute(
        select(func.count(Refund.id)).where(
            func.date_trunc("month", Refund.refund_date) == func.date_trunc("month", refund_date)
        )
    ).scalar() or 0
    return f"REF-{refund_date.strftime('%Y%m')}-{count + 1:04d}"


def _generate_writeoff_number(db: Session, writeoff_date: date) -> str:
    count = db.execute(
        select(func.count(WriteOff.id)).where(
            func.date_trunc("month", WriteOff.writeoff_date) == func.date_trunc("month", writeoff_date)
        )
    ).scalar() or 0
    return f"WO-{writeoff_date.strftime('%Y%m')}-{count + 1:04d}"


def _get_unpaid_amount(invoice: Invoice) -> Decimal:
    return round_money(
        D(invoice.total_amount)
        - D(invoice.paid_amount)
        + D(invoice.refunded_amount)
        - D(invoice.written_off_amount)
    )


def receive_payment(db: Session, data: PaymentCreate) -> Payment:
    contract = db.get(Contract, data.contract_id)
    if not contract:
        raise ValueError(f"Contract {data.contract_id} not found")

    existing = db.execute(
        select(Payment).where(Payment.external_transaction_id == data.external_transaction_id)
    ).scalar_one_or_none()
    if existing:
        raise DuplicatePaymentError(
            f"Payment with external_transaction_id '{data.external_transaction_id}' already exists "
            f"(payment_number={existing.payment_number})"
        )

    payment_amount = round_money(data.amount)
    payment_ccy = data.currency.upper()

    payment_number = _generate_payment_number(db, data.payment_date)
    payment = Payment(
        payment_number=payment_number,
        external_transaction_id=data.external_transaction_id,
        contract_id=data.contract_id,
        payment_date=data.payment_date,
        currency=payment_ccy,
        amount=payment_amount,
        payer=data.payer,
        notes=data.notes,
    )
    db.add(payment)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise DuplicatePaymentError(
            f"Payment with external_transaction_id '{data.external_transaction_id}' already exists "
            f"(concurrent duplicate detected)"
        )

    remaining_payment = payment_amount
    total_applied_in_invoice_ccy = ZERO
    fx_rate_used = None
    fx_version_used = None
    invoices = []

    if data.invoice_ids:
        invoices = list(
            db.execute(
                select(Invoice)
                .where(Invoice.id.in_(data.invoice_ids), Invoice.contract_id == data.contract_id)
                .with_for_update()
                .order_by(Invoice.invoice_date)
            ).scalars().all()
        )
        if len(invoices) != len(data.invoice_ids):
            raise ValueError("One or more invoices not found or not belonging to contract")

        for invoice in invoices:
            if invoice.status not in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIAL_PAID):
                raise InvalidPaymentStateError(
                    f"Invoice {invoice.invoice_number} is {invoice.status}, cannot receive payment"
                )

            unpaid = _get_unpaid_amount(invoice)
            if unpaid <= ZERO:
                continue

            if payment_ccy == invoice.currency:
                available = remaining_payment
                fx_rate = D("1")
                fx_version = 0
            else:
                rate, version = get_rate(db, payment_ccy, invoice.currency, data.payment_date)
                available = round_money(remaining_payment * rate)
                fx_rate = rate
                fx_version = version
                fx_rate_used = rate
                fx_version_used = version

            apply_amount_in_invoice_ccy = min(unpaid, available)

            if payment_ccy != invoice.currency:
                apply_in_pmt_ccy = round_money(apply_amount_in_invoice_ccy / fx_rate)
            else:
                apply_in_pmt_ccy = apply_amount_in_invoice_ccy

            remaining_payment = round_money(remaining_payment - apply_in_pmt_ccy)
            total_applied_in_invoice_ccy += apply_amount_in_invoice_ccy

            if apply_amount_in_invoice_ccy > ZERO:
                db.add(
                    PaymentApplication(
                        payment_id=payment.id,
                        invoice_id=invoice.id,
                        amount_applied=apply_amount_in_invoice_ccy,
                    )
                )
                invoice.paid_amount = round_money(D(invoice.paid_amount) + apply_amount_in_invoice_ccy)
                new_unpaid = _get_unpaid_amount(invoice)
                if new_unpaid <= ZERO:
                    invoice.status = InvoiceStatus.SETTLED
                else:
                    invoice.status = InvoiceStatus.PARTIAL_PAID

    payment.exchange_rate = fx_rate_used
    payment.exchange_rate_version = fx_version_used

    first_invoice = invoices[0] if invoices else None
    invoice_ccy_for_entry = first_invoice.currency if first_invoice else payment_ccy
    applied_for_entry = total_applied_in_invoice_ccy if invoices else ZERO
    fx_for_entry = fx_rate_used if fx_rate_used else D("1")

    record_payment_received(
        db,
        payment_id=payment.id,
        payment_number=payment.payment_number,
        payment_date=data.payment_date,
        payment_currency=payment_ccy,
        payment_amount=payment_amount,
        invoice_currency=invoice_ccy_for_entry,
        applied_amount_in_invoice_ccy=applied_for_entry,
        exchange_rate=fx_for_entry,
    )

    db.flush()
    return payment


def create_refund(db: Session, data: RefundCreate) -> Refund:
    invoice = db.get(Invoice, data.invoice_id)
    if not invoice:
        raise ValueError(f"Invoice {data.invoice_id} not found")
    if invoice.status not in (InvoiceStatus.PARTIAL_PAID, InvoiceStatus.SETTLED):
        raise InvalidPaymentStateError(
            f"Invoice {invoice.invoice_number} is {invoice.status}, cannot refund"
        )

    max_refundable = round_money(D(invoice.paid_amount) - D(invoice.refunded_amount))
    refund_amount = round_money(data.amount)
    if refund_amount > max_refundable:
        raise PaymentExceedsUnpaidError(
            f"Refund amount {refund_amount} exceeds refundable amount {max_refundable}"
        )

    refund_number = _generate_refund_number(db, data.refund_date)
    refund = Refund(
        refund_number=refund_number,
        payment_id=data.payment_id,
        invoice_id=data.invoice_id,
        refund_date=data.refund_date,
        amount=refund_amount,
        currency=data.currency.upper(),
        reason=data.reason,
    )
    db.add(refund)
    db.flush()

    invoice.refunded_amount = round_money(D(invoice.refunded_amount) + refund_amount)
    new_unpaid = _get_unpaid_amount(invoice)
    if new_unpaid > ZERO:
        if invoice.status == InvoiceStatus.SETTLED:
            invoice.status = InvoiceStatus.PARTIAL_PAID

    record_refund(
        db,
        refund_id=refund.id,
        refund_number=refund.refund_number,
        refund_date=data.refund_date,
        amount=refund_amount,
        currency=data.currency.upper(),
        invoice_number=invoice.invoice_number,
    )

    db.flush()
    return refund


def create_write_off(db: Session, data: WriteOffCreate) -> WriteOff:
    invoice = db.get(Invoice, data.invoice_id)
    if not invoice:
        raise ValueError(f"Invoice {data.invoice_id} not found")
    if invoice.status not in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIAL_PAID):
        raise InvalidPaymentStateError(
            f"Invoice {invoice.invoice_number} is {invoice.status}, cannot write off"
        )

    max_writeoff = _get_unpaid_amount(invoice)
    wo_amount = round_money(data.amount)
    if wo_amount > max_writeoff:
        raise PaymentExceedsUnpaidError(
            f"Write-off amount {wo_amount} exceeds unpaid amount {max_writeoff}"
        )

    if data.netting_invoice_id:
        netting = db.get(Invoice, data.netting_invoice_id)
        if not netting:
            raise ValueError(f"Netting invoice {data.netting_invoice_id} not found")

    writeoff_number = _generate_writeoff_number(db, data.writeoff_date)
    writeoff = WriteOff(
        writeoff_number=writeoff_number,
        invoice_id=data.invoice_id,
        writeoff_date=data.writeoff_date,
        amount=wo_amount,
        currency=data.currency.upper(),
        reason=data.reason,
        netting_invoice_id=data.netting_invoice_id,
    )
    db.add(writeoff)
    db.flush()

    invoice.written_off_amount = round_money(D(invoice.written_off_amount) + wo_amount)
    new_unpaid = _get_unpaid_amount(invoice)
    if new_unpaid <= ZERO:
        invoice.status = InvoiceStatus.SETTLED

    record_write_off(
        db,
        writeoff_id=writeoff.id,
        writeoff_number=writeoff.writeoff_number,
        writeoff_date=data.writeoff_date,
        amount=wo_amount,
        currency=data.currency.upper(),
        invoice_number=invoice.invoice_number,
    )

    db.flush()
    return writeoff


def get_payment(db: Session, payment_id: int) -> Payment | None:
    return db.get(Payment, payment_id)


def list_payments(db: Session, contract_id: int | None = None) -> list[Payment]:
    stmt = select(Payment)
    if contract_id:
        stmt = stmt.where(Payment.contract_id == contract_id)
    return list(db.execute(stmt).scalars().all())


def list_refunds(db: Session, invoice_id: int | None = None) -> list[Refund]:
    stmt = select(Refund)
    if invoice_id:
        stmt = stmt.where(Refund.invoice_id == invoice_id)
    return list(db.execute(stmt).scalars().all())


def list_write_offs(db: Session, invoice_id: int | None = None) -> list[WriteOff]:
    stmt = select(WriteOff)
    if invoice_id:
        stmt = stmt.where(WriteOff.invoice_id == invoice_id)
    return list(db.execute(stmt).scalars().all())
