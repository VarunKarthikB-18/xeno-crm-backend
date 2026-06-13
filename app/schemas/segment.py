from __future__ import annotations

from datetime import datetime
from typing import Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator


SUPPORTED_FIELDS = Literal[
    "total_spend",
    "visit_count",
    "city",
    "days_since_last_order",
    "days_since_created",
]

ALL_OPERATORS = Literal[">=", "<=", ">", "<", "=", "!="]

_NUMERIC_FIELDS = frozenset({"total_spend", "visit_count", "days_since_last_order", "days_since_created"})
_STRING_FIELDS = frozenset({"city"})
_STRING_OPS = frozenset({"=", "!="})


class Condition(BaseModel):
    field: SUPPORTED_FIELDS
    operator: ALL_OPERATORS
    value: float | int | str

    @model_validator(mode="after")
    def _validate_field_op_value(self) -> "Condition":
        if self.field in _STRING_FIELDS:
            if not isinstance(self.value, str):
                raise ValueError(f"Field '{self.field}' requires a string value.")
            if self.operator not in _STRING_OPS:
                raise ValueError(
                    f"Field '{self.field}' only supports operators: {sorted(_STRING_OPS)}"
                )
        elif self.field in _NUMERIC_FIELDS and isinstance(self.value, str):
            raise ValueError(f"Field '{self.field}' requires a numeric value.")
        return self


class RuleGroup(BaseModel):
    operator: Literal["AND", "OR"]
    rules: list[Union[RuleGroup, Condition]] = Field(default_factory=list)


RuleGroup.model_rebuild()


# ── Request / Response schemas ───────────────────────────────────────────────

class SegmentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    conditions: RuleGroup


class SegmentUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    conditions: RuleGroup | None = None


class SegmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str | None
    conditions: dict
    preview_count: int
    created_by: str
    created_at: datetime


class CustomerSample(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    email: str
    city: str | None
    total_spend: float
    visit_count: int
    last_order_at: datetime | None
    created_at: datetime


class PreviewRequest(BaseModel):
    conditions: RuleGroup


class PreviewResponse(BaseModel):
    total_count: int
    sample: list[CustomerSample]
