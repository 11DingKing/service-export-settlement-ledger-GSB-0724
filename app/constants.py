from __future__ import annotations

from enum import Enum


class ContractStatus(str, Enum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class MilestoneStatus(str, Enum):
    PLANNED = "PLANNED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class ChargeType(str, Enum):
    EQUIPMENT = "EQUIPMENT"
    SOFTWARE_LICENSE = "SOFTWARE_LICENSE"
    TRAINING = "TRAINING"
    OPS_SUPPORT = "OPS_SUPPORT"
    LOCALIZATION = "LOCALIZATION"
    USAGE = "USAGE"


class BillingMode(str, Enum):
    FIXED_PREPAYMENT = "FIXED_PREPAYMENT"
    USAGE_METERED = "USAGE_METERED"
    TIERED_DISCOUNT = "TIERED_DISCOUNT"


class InvoiceStatus(str, Enum):
    DRAFT = "DRAFT"
    ISSUED = "ISSUED"
    PARTIAL = "PARTIAL"
    SETTLED = "SETTLED"
    VOID = "VOID"


class EventType(str, Enum):
    INVOICE_ISSUED = "INVOICE_ISSUED"
    PAYMENT_RECEIVED = "PAYMENT_RECEIVED"
    REFUND = "REFUND"
    REVERSAL = "REVERSAL"


class AccountCode(str, Enum):
    AR = "1100"              # Accounts Receivable
    CASH = "1000"            # Cash
    REVENUE_EQUIPMENT = "4000"
    REVENUE_SOFTWARE = "4001"
    REVENUE_TRAINING = "4002"
    REVENUE_OPS = "4003"
    REVENUE_LOCALIZATION = "4004"
    REVENUE_USAGE = "4005"
    DISCOUNT = "4100"        # Contra-revenue discount
    SLA_PENALTY = "4200"     # Contra-revenue SLA penalty
    FX_GAIN_LOSS = "4900"
    ROUNDING = "4999"
    BAD_DEBT = "4300"        # Write-off / reversal
    REFUND_LIABILITY = "2000"
    TAX_PAYABLE = "2100"
    UNAPPLIED_CASH = "2200"


ACCOUNT_NAMES: dict[str, str] = {
    AccountCode.AR: "Accounts Receivable",
    AccountCode.CASH: "Cash",
    AccountCode.REVENUE_EQUIPMENT: "Revenue - Equipment",
    AccountCode.REVENUE_SOFTWARE: "Revenue - Software License",
    AccountCode.REVENUE_TRAINING: "Revenue - Training",
    AccountCode.REVENUE_OPS: "Revenue - Ops Support",
    AccountCode.REVENUE_LOCALIZATION: "Revenue - Localization",
    AccountCode.REVENUE_USAGE: "Revenue - Usage",
    AccountCode.DISCOUNT: "Discount Given",
    AccountCode.SLA_PENALTY: "SLA Penalty",
    AccountCode.FX_GAIN_LOSS: "FX Gain/Loss",
    AccountCode.ROUNDING: "Rounding Difference",
    AccountCode.BAD_DEBT: "Bad Debt / Write-off",
    AccountCode.REFUND_LIABILITY: "Refund Liability",
    AccountCode.TAX_PAYABLE: "Tax Payable",
    AccountCode.UNAPPLIED_CASH: "Unapplied Cash",
}

CHARGE_REVENUE_ACCOUNT: dict[ChargeType, AccountCode] = {
    ChargeType.EQUIPMENT: AccountCode.REVENUE_EQUIPMENT,
    ChargeType.SOFTWARE_LICENSE: AccountCode.REVENUE_SOFTWARE,
    ChargeType.TRAINING: AccountCode.REVENUE_TRAINING,
    ChargeType.OPS_SUPPORT: AccountCode.REVENUE_OPS,
    ChargeType.LOCALIZATION: AccountCode.REVENUE_LOCALIZATION,
    ChargeType.USAGE: AccountCode.REVENUE_USAGE,
}

CURRENCY_DECIMALS: dict[str, int] = {
    "USD": 2, "EUR": 2, "GBP": 2, "CNY": 2, "JPY": 0, "KRW": 0, "SGD": 2, "HKD": 2, "AUD": 2, "CAD": 2,
}


def currency_decimals(ccy: str) -> int:
    return CURRENCY_DECIMALS.get(ccy.upper(), 2)
