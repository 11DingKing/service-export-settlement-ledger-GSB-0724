from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models.contract import ContractStatus, LineItemType, MilestoneStatus


class LineItemCreate(BaseModel):
    line_type: LineItemType
    description: str
    unit_price: Decimal
    quantity: Decimal
    sort_order: int = 0


class LineItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    line_type: LineItemType
    description: str
    unit_price: Decimal
    quantity: Decimal
    amount: Decimal
    sort_order: int


class MilestoneCreate(BaseModel):
    name: str
    description: Optional[str] = None
    due_date: date
    amount: Decimal
    billing_percentage: Decimal = Decimal("0")


class MilestoneResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: Optional[str]
    due_date: date
    status: MilestoneStatus
    amount: Decimal
    billing_percentage: Decimal
    achieved_date: Optional[date]


class MilestoneAchieve(BaseModel):
    achieved_date: date


class DiscountTierCreate(BaseModel):
    lower_bound: Decimal
    upper_bound: Optional[Decimal] = None
    discount_percentage: Decimal
    sort_order: int = 0


class DiscountTierResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    lower_bound: Decimal
    upper_bound: Optional[Decimal]
    discount_percentage: Decimal
    sort_order: int


class SLAPenaltyRuleCreate(BaseModel):
    metric_name: str
    threshold: Decimal
    penalty_type: str = "percentage"
    penalty_value: Decimal
    breach_direction: str = "below"
    description: Optional[str] = None


class SLAPenaltyRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    metric_name: str
    threshold: Decimal
    penalty_type: str
    penalty_value: Decimal
    breach_direction: str
    description: Optional[str]


class ContractCreate(BaseModel):
    contract_number: str
    customer_name: str
    contract_date: date
    currency: str = Field(..., min_length=3, max_length=3)
    notes: Optional[str] = None
    line_items: list[LineItemCreate] = []
    milestones: list[MilestoneCreate] = []
    discount_tiers: list[DiscountTierCreate] = []
    sla_penalty_rules: list[SLAPenaltyRuleCreate] = []


class ContractResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    contract_number: str
    customer_name: str
    contract_date: date
    currency: str
    status: ContractStatus
    total_amount: Decimal
    notes: Optional[str]
    created_at: datetime
    line_items: list[LineItemResponse] = []
    milestones: list[MilestoneResponse] = []
    discount_tiers: list[DiscountTierResponse] = []
    sla_penalty_rules: list[SLAPenaltyRuleResponse] = []


class ContractActivate(BaseModel):
    pass


class UsageRecordCreate(BaseModel):
    description: str
    quantity: Decimal
    unit_price: Decimal
    usage_date: date


class UsageRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal
    usage_date: date
    billed: bool
