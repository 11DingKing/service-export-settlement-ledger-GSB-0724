"""Enumerations shared across models and services."""
from __future__ import annotations

import enum


class ContractStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    CLOSED = "closed"


class MilestoneStatus(str, enum.Enum):
    PENDING = "pending"
    DELIVERED = "delivered"
    BILLED = "billed"


class InvoiceStatus(str, enum.Enum):
    """Invoice lifecycle. Transitions are enforced in the invoice service."""

    DRAFT = "draft"            # 草稿
    ISSUED = "issued"          # 已开具
    PARTIALLY_PAID = "partially_paid"  # 部分收款
    SETTLED = "settled"        # 已结清
    VOID = "void"              # 已作废


class LineType(str, enum.Enum):
    """Kind of an invoice line, used for billing/reporting."""

    DEVICE = "device"
    LICENSE = "license"
    TRAINING = "training"
    OPERATION = "operation"
    LOCALIZATION = "localization"
    USAGE = "usage"
    PREPAYMENT = "prepayment"
    ADJUSTMENT = "adjustment"


class JournalEntryType(str, enum.Enum):
    INVOICE_ISSUE = "invoice_issue"
    PAYMENT = "payment"
    PREPAYMENT = "prepayment"
    REFUND = "refund"
    REVERSAL = "reversal"


class Account(str, enum.Enum):
    """Chart of accounts. Debit-normal: AR, CASH, DISCOUNT, PENALTY, FX_ROUNDING.
    Credit-normal: REVENUE, CONTRACT_LIABILITY."""

    ACCOUNTS_RECEIVABLE = "accounts_receivable"
    CASH = "cash"
    REVENUE = "revenue"
    DISCOUNT = "discount"          # contra-revenue (debit)
    SLA_PENALTY = "sla_penalty"    # contra-revenue (debit)
    CONTRACT_LIABILITY = "contract_liability"  # prepayments (credit)
    FX_ROUNDING = "fx_rounding"    # rounding residual sink


class PaymentStatus(str, enum.Enum):
    APPLIED = "applied"
    REVERSED = "reversed"
