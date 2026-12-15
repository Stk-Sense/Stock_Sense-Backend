"""API request and response models."""

import re
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class BacktestCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    strategy_id: uuid.UUID
    strategy_version: Optional[int] = Field(default=None, ge=1, description="Defaults to the latest version")
    symbol: str = Field(min_length=3, max_length=32, json_schema_extra={"example": "BTC/USDT"})
    timeframe: str = Field(json_schema_extra={"example": "1h"})
    start_ts: Optional[int] = Field(default=None, ge=0, description="Inclusive, epoch milliseconds")
    end_ts: Optional[int] = Field(default=None, ge=0, description="Exclusive, epoch milliseconds")
    initial_cash: float = Field(default=100_000.0, gt=0, le=1e12)
    maker_fee_bps: float = Field(default=2.0, ge=0, le=1000)
    taker_fee_bps: float = Field(default=4.0, ge=0, le=1000)
    slippage_bps: float = Field(default=5.0, ge=0, le=1000)

    @field_validator("timeframe")
    @classmethod
    def _timeframe_format(cls, value: str) -> str:
        if re.fullmatch(r"[1-9]\d*[mhdw]", value) is None:
            raise ValueError("Timeframe must look like 15m, 1h, 4h or 1d")
        return value

    @field_validator("symbol")
    @classmethod
    def _symbol_format(cls, value: str) -> str:
        # The symbol becomes a data lake directory name, so path characters must never get through.
        if re.fullmatch(r"[A-Za-z0-9]+/[A-Za-z0-9]+(:[A-Za-z0-9]+)?", value) is None:
            raise ValueError("Symbol must look like BTC/USDT")
        return value.upper()

    @model_validator(mode="after")
    def _range_order(self) -> "BacktestCreate":
        if self.start_ts is not None and self.end_ts is not None and self.start_ts >= self.end_ts:
            raise ValueError("start_ts must be before end_ts")
        return self


Status = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]


class BacktestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    strategy_id: uuid.UUID
    strategy_version: int
    strategy_name: str
    exchange: str
    symbol: str
    timeframe: str
    start_ts: Optional[int]
    end_ts: Optional[int]
    initial_cash: float
    maker_fee_bps: float
    taker_fee_bps: float
    slippage_bps: float
    status: Status
    error: Optional[str]
    summary: Optional[dict[str, Any]]
    created_at: datetime
    started_at: Optional[datetime]
    finished_at: Optional[datetime]


class BacktestDetail(BacktestOut):
    definition: dict[str, Any]
    trade_statistics: Optional[dict[str, Any]]
    equity_curve: Optional[list[dict[str, Any]]]
    trades: Optional[list[dict[str, Any]]]


class BacktestList(BaseModel):
    items: list[BacktestOut]
    total: int
