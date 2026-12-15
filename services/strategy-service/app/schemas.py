"""API request and response models."""

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from strategy_dsl import ValidationIssue


class StrategyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    definition: dict[str, Any]


class VersionCreate(BaseModel):
    definition: dict[str, Any]
    change_note: str = Field(default="", max_length=2000)


class ValidateRequest(BaseModel):
    definition: dict[str, Any]


class ValidateResponse(BaseModel):
    valid: bool
    issues: list[ValidationIssue] = []


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    strategy_id: uuid.UUID
    version: int
    definition: dict[str, Any]
    change_note: str
    created_at: datetime


class StrategyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    latest_version: int
    archived_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class StrategyDetail(StrategyOut):
    definition: dict[str, Any]


class StrategyList(BaseModel):
    items: list[StrategyOut]
    total: int
