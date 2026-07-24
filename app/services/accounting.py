from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.accounting import AccountingEntry
from app.services.decimal_utils import D, round_money, sum_rounded, ZERO

CHART_OF_ACCOUNTS = {
    "1122": ("Accounts Receivable - Trade", "asset"),
    "1123": ("Accounts Receivable - Unapplied Cash", "asset"),
    "5001": ("Revenue - Equipment", "revenue"),
    "5002": ("Revenue - Software License", "revenue"),
    "5003": ("Revenue - Training", "revenue"),
    "5004": ("Revenue - Operations", "revenue"),
    "5005": ("Revenue - Localization", "revenue"),
    "4001": ("Cash and Bank", "asset"),
    "4200": ("Exchange Gain/Loss", "gain_loss"),
    "4300": ("Rounding Difference", "gain_loss"),
    "5100": ("Discount Given", "contra_revenue"),
    "5200": ("SLA Penalty Expense", "contra_revenue"),
    "5301": ("Refunds - Returns", "contra_revenue"),
    "5400": ("Bad Debt Expense / Write-off", "expense"),
}


class UnbalancedEntryError(Exception):
    pass


def _generate_entry_number(db: Session, entry_date: date, prefix: str) -> str:
    count = db.execute(
        select(func.count(AccountingEntry.id)).where(
            AccountingEntry.entry_date == entry_date,
            AccountingEntry.transaction_type == prefix,
        )
    ).scalar() or 0
    return f"{prefix}-{entry_date.strftime('%Y%m%d')}-{count + 1:04d}"


def _create_entries(
    db: Session,
    entry_date: date,
    transaction_type: str,
    reference_id: int,
    reference_type: str,
    lines: list[dict[str, Any]],
    currency: str,
) -> list[AccountingEntry]:
    entry_number = _generate_entry_number(db, entry_date, transaction_type)
    debit_total = ZERO
    credit_total = ZERO
    entries = []

    for idx, line in enumerate(lines, start=1):
        debit = round_money(D(line.get("debit", ZERO)))
        credit = round_money(D(line.get("credit", ZERO)))
        debit_total += debit
        credit_total += credit

        account_code = line["account_code"]
        account_name = CHART_OF_ACCOUNTS.get(account_code, (account_code, ""))[0]

        entry = AccountingEntry(
            entry_date=entry_date,
            entry_number=entry_number,
            transaction_type=transaction_type,
            reference_id=reference_id,
            reference_type=reference_type,
            line_number=idx,
            account_code=account_code,
            account_name=account_name,
            debit_amount=debit,
            credit_amount=credit,
            currency=currency,
            description=line["description"],
        )
        db.add(entry)
        entries.append(entry)

    if round_money(debit_total) != round_money(credit_total):
        db.rollback()
        raise UnbalancedEntryError(
            f"Entry {entry_number} not balanced: debits={debit_total}, credits={credit_total}"
        )

    db.flush()
    return entries


def record_invoice_issued(
    db: Session,
    invoice_id: int,
    invoice_number: str,
    invoice_date: date,
    currency: str,
    lines: list[dict[str, Any]],
    subtotal: Decimal,
    discount_amount: Decimal,
    penalty_amount: Decimal,
    total_amount: Decimal,
    rounding_difference: Decimal,
) -> list[AccountingEntry]:
    entry_lines = []
    revenue_account_map = {
        "equipment": "5001",
        "software_license": "5002",
        "training": "5003",
        "operations": "5004",
        "localization": "5005",
    }

    for line in lines:
        account = revenue_account_map.get(line.get("line_type", ""), "5001")
        net = round_money(D(line["net_amount"]))
        entry_lines.append(
            {
                "account_code": account,
                "credit": net,
                "description": f"Revenue: {line['description']} - Invoice {invoice_number}",
            }
        )

    if D(discount_amount) != ZERO:
        entry_lines.append(
            {
                "account_code": "5100",
                "debit": round_money(discount_amount),
                "description": f"Discount on Invoice {invoice_number}",
            }
        )

    if D(penalty_amount) != ZERO:
        entry_lines.append(
            {
                "account_code": "5200",
                "debit": round_money(penalty_amount),
                "description": f"SLA Penalty credit on Invoice {invoice_number}",
            }
        )

    if D(rounding_difference) != ZERO:
        rd = round_money(rounding_difference)
        if rd > ZERO:
            entry_lines.append(
                {
                    "account_code": "4300",
                    "credit": rd,
                    "description": f"Rounding difference on Invoice {invoice_number}",
                }
            )
        else:
            entry_lines.append(
                {
                    "account_code": "4300",
                    "debit": abs(rd),
                    "description": f"Rounding difference on Invoice {invoice_number}",
                }
            )

    entry_lines.append(
        {
            "account_code": "1122",
            "debit": round_money(total_amount),
            "description": f"Accounts Receivable - Invoice {invoice_number}",
        }
    )

    return _create_entries(
        db,
        entry_date=invoice_date,
        transaction_type="INV_ISSUE",
        reference_id=invoice_id,
        reference_type="invoice",
        lines=entry_lines,
        currency=currency,
    )


def record_payment_received(
    db: Session,
    payment_id: int,
    payment_number: str,
    payment_date: date,
    payment_currency: str,
    payment_amount: Decimal,
    invoice_currency: str,
    applied_amount_in_invoice_ccy: Decimal,
    exchange_rate: Decimal,
) -> list[AccountingEntry]:
    entry_lines = []
    pmt_amt = round_money(payment_amount)
    applied = round_money(applied_amount_in_invoice_ccy)

    if payment_currency == invoice_currency:
        entry_lines.append(
            {
                "account_code": "4001",
                "debit": pmt_amt,
                "description": f"Cash received - Payment {payment_number}",
            }
        )
        entry_lines.append(
            {
                "account_code": "1122",
                "credit": applied,
                "description": f"AR cleared - Payment {payment_number}",
            }
        )
        if pmt_amt != applied:
            diff = round_money(pmt_amt - applied)
            if diff > ZERO:
                entry_lines.append(
                    {
                        "account_code": "1123",
                        "credit": diff,
                        "description": f"Unapplied cash - Payment {payment_number}",
                    }
                )
            else:
                entry_lines.append(
                    {
                        "account_code": "1123",
                        "debit": abs(diff),
                        "description": f"Applied from unapplied cash - Payment {payment_number}",
                    }
                )
    else:
        entry_lines.append(
            {
                "account_code": "4001",
                "debit": pmt_amt,
                "description": f"Cash received ({payment_currency}) - Payment {payment_number}",
            }
        )
        entry_lines.append(
            {
                "account_code": "1122",
                "credit": applied,
                "description": f"AR cleared ({invoice_currency}) - Payment {payment_number}",
            }
        )
        converted_pmt = round_money(pmt_amt * D(exchange_rate))
        fx_diff = round_money(converted_pmt - applied)
        if fx_diff != ZERO:
            if fx_diff > ZERO:
                entry_lines.append(
                    {
                        "account_code": "4200",
                        "credit": fx_diff,
                        "description": f"FX gain - Payment {payment_number}",
                    }
                )
            else:
                entry_lines.append(
                    {
                        "account_code": "4200",
                        "debit": abs(fx_diff),
                        "description": f"FX loss - Payment {payment_number}",
                    }
                )

    return _create_entries(
        db,
        entry_date=payment_date,
        transaction_type="PMT_RCV",
        reference_id=payment_id,
        reference_type="payment",
        lines=entry_lines,
        currency=payment_currency,
    )


def record_refund(
    db: Session,
    refund_id: int,
    refund_number: str,
    refund_date: date,
    amount: Decimal,
    currency: str,
    invoice_number: str,
) -> list[AccountingEntry]:
    amt = round_money(amount)
    entry_lines = [
        {
            "account_code": "1122",
            "debit": amt,
            "description": f"AR re-established - refund {refund_number} on Invoice {invoice_number}",
        },
        {
            "account_code": "4001",
            "credit": amt,
            "description": f"Cash refunded - {refund_number} for Invoice {invoice_number}",
        },
        {
            "account_code": "5301",
            "debit": amt,
            "description": f"Refund expense - {refund_number}",
        },
        {
            "account_code": "5001",
            "credit": amt,
            "description": f"Revenue reversed - refund {refund_number}",
        },
    ]
    return _create_entries(
        db,
        entry_date=refund_date,
        transaction_type="REFUND",
        reference_id=refund_id,
        reference_type="refund",
        lines=entry_lines,
        currency=currency,
    )


def record_write_off(
    db: Session,
    writeoff_id: int,
    writeoff_number: str,
    writeoff_date: date,
    amount: Decimal,
    currency: str,
    invoice_number: str,
) -> list[AccountingEntry]:
    amt = round_money(amount)
    entry_lines = [
        {
            "account_code": "5400",
            "debit": amt,
            "description": f"Bad debt write-off - {writeoff_number} for Invoice {invoice_number}",
        },
        {
            "account_code": "1122",
            "credit": amt,
            "description": f"AR written off - {writeoff_number} for Invoice {invoice_number}",
        },
    ]
    return _create_entries(
        db,
        entry_date=writeoff_date,
        transaction_type="WRITEOFF",
        reference_id=writeoff_id,
        reference_type="writeoff",
        lines=entry_lines,
        currency=currency,
    )


def get_account_balance(
    db: Session,
    account_code: str,
    currency: str | None = None,
) -> Decimal:
    stmt = select(
        func.coalesce(func.sum(AccountingEntry.debit_amount), ZERO),
        func.coalesce(func.sum(AccountingEntry.credit_amount), ZERO),
    ).where(AccountingEntry.account_code == account_code)
    if currency:
        stmt = stmt.where(AccountingEntry.currency == currency)
    row = db.execute(stmt).one()
    return round_money(D(row[0]) - D(row[1]))


def get_trial_balance(db: Session) -> list[dict[str, Any]]:
    stmt = select(
        AccountingEntry.account_code,
        AccountingEntry.account_name,
        AccountingEntry.currency,
        func.coalesce(func.sum(AccountingEntry.debit_amount), ZERO).label("total_debit"),
        func.coalesce(func.sum(AccountingEntry.credit_amount), ZERO).label("total_credit"),
    ).group_by(
        AccountingEntry.account_code,
        AccountingEntry.account_name,
        AccountingEntry.currency,
    )
    results = []
    total_debits = ZERO
    total_credits = ZERO
    for row in db.execute(stmt):
        debit = round_money(D(row.total_debit))
        credit = round_money(D(row.total_credit))
        balance = round_money(debit - credit)
        total_debits += debit
        total_credits += credit
        results.append(
            {
                "account_code": row.account_code,
                "account_name": row.account_name,
                "currency": row.currency,
                "total_debit": str(debit),
                "total_credit": str(credit),
                "balance": str(balance),
            }
        )
    results.append(
        {
            "account_code": "TOTAL",
            "account_name": "Trial Balance Total",
            "currency": "*",
            "total_debit": str(round_money(total_debits)),
            "total_credit": str(round_money(total_credits)),
            "balance": str(round_money(total_debits - total_credits)),
        }
    )
    return results
