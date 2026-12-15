"""Strategy CRUD, immutable versioning and DSL validation endpoints."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import StrategyRow, StrategyVersionRow, _now, get_db
from app.schemas import (
    StrategyCreate,
    StrategyDetail,
    StrategyList,
    StrategyOut,
    ValidateRequest,
    ValidateResponse,
    VersionCreate,
    VersionOut,
)
from common.errors import AppError, ErrorCode
from strategy_dsl import DslValidationError, describe_catalog, parse_definition

router = APIRouter(tags=["Strategies"])


def _validated(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate a definition and return its normalized form, with defaults filled in."""
    try:
        return parse_definition(raw).model_dump(mode="json", exclude_none=True)
    except DslValidationError as exc:
        raise AppError(
            message="Strategy definition is invalid",
            code=ErrorCode.INVALID_INPUT,
            status_code=422,
            details={"issues": [issue.model_dump() for issue in exc.issues]},
        ) from exc


def _get_strategy(db: Session, strategy_id: uuid.UUID, for_update: bool = False) -> StrategyRow:
    query = select(StrategyRow).where(StrategyRow.id == strategy_id)
    if for_update:
        query = query.with_for_update()
    row = db.scalar(query)
    if row is None:
        raise AppError(
            message=f"Strategy '{strategy_id}' not found",
            code=ErrorCode.NOT_FOUND,
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return row


def _get_version(db: Session, strategy_id: uuid.UUID, version: int) -> StrategyVersionRow:
    row = db.get(StrategyVersionRow, (strategy_id, version))
    if row is None:
        raise AppError(
            message=f"Strategy '{strategy_id}' has no version {version}",
            code=ErrorCode.NOT_FOUND,
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return row


@router.get("/indicators")
def list_indicators() -> dict[str, Any]:
    """The indicators a strategy may use, with their parameters and outputs."""
    return {"items": describe_catalog()}


@router.post("/strategies/validate", response_model=ValidateResponse)
def validate_definition(body: ValidateRequest) -> ValidateResponse:
    """Check a definition without saving it. An invalid definition is a 200 with issues."""
    try:
        parse_definition(body.definition)
    except DslValidationError as exc:
        return ValidateResponse(valid=False, issues=exc.issues)
    return ValidateResponse(valid=True)


@router.post("/strategies", response_model=StrategyDetail, status_code=status.HTTP_201_CREATED)
def create_strategy(body: StrategyCreate, db: Session = Depends(get_db)) -> StrategyDetail:
    definition = _validated(body.definition)
    strategy = StrategyRow(name=body.name.strip(), description=body.description, latest_version=1)
    strategy.versions.append(StrategyVersionRow(version=1, definition=definition))
    db.add(strategy)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            message=f"A strategy named '{strategy.name}' already exists",
            code=ErrorCode.CONFLICT,
            status_code=status.HTTP_409_CONFLICT,
        ) from exc
    db.refresh(strategy)
    return StrategyDetail(**StrategyOut.model_validate(strategy).model_dump(), definition=definition)


@router.get("/strategies", response_model=StrategyList)
def list_strategies(
    include_archived: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> StrategyList:
    condition = True if include_archived else StrategyRow.archived_at.is_(None)
    total = db.scalar(select(func.count()).select_from(StrategyRow).where(condition)) or 0
    rows = db.scalars(
        select(StrategyRow).where(condition).order_by(StrategyRow.updated_at.desc()).limit(limit).offset(offset)
    ).all()
    return StrategyList(items=[StrategyOut.model_validate(row) for row in rows], total=total)


@router.get("/strategies/{strategy_id}", response_model=StrategyDetail)
def get_strategy(strategy_id: uuid.UUID, db: Session = Depends(get_db)) -> StrategyDetail:
    strategy = _get_strategy(db, strategy_id)
    latest = _get_version(db, strategy_id, strategy.latest_version)
    return StrategyDetail(**StrategyOut.model_validate(strategy).model_dump(), definition=latest.definition)


@router.delete("/strategies/{strategy_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_strategy(strategy_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    """Soft delete: past backtests still refer to this strategy's versions."""
    strategy = _get_strategy(db, strategy_id, for_update=True)
    if strategy.archived_at is None:
        strategy.archived_at = _now()
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/strategies/{strategy_id}/versions", response_model=VersionOut, status_code=status.HTTP_201_CREATED)
def create_version(strategy_id: uuid.UUID, body: VersionCreate, db: Session = Depends(get_db)) -> StrategyVersionRow:
    definition = _validated(body.definition)
    # The row lock serializes concurrent writers, so version numbers have no gaps or duplicates.
    strategy = _get_strategy(db, strategy_id, for_update=True)
    if strategy.archived_at is not None:
        raise AppError(
            message="Archived strategies cannot receive new versions",
            code=ErrorCode.CONFLICT,
            status_code=status.HTTP_409_CONFLICT,
        )
    strategy.latest_version += 1
    version = StrategyVersionRow(
        strategy_id=strategy_id,
        version=strategy.latest_version,
        definition=definition,
        change_note=body.change_note,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


@router.get("/strategies/{strategy_id}/versions", response_model=list[VersionOut])
def list_versions(strategy_id: uuid.UUID, db: Session = Depends(get_db)) -> list[StrategyVersionRow]:
    _get_strategy(db, strategy_id)
    return list(
        db.scalars(
            select(StrategyVersionRow)
            .where(StrategyVersionRow.strategy_id == strategy_id)
            .order_by(StrategyVersionRow.version.desc())
        )
    )


@router.get("/strategies/{strategy_id}/versions/{version}", response_model=VersionOut)
def get_version(strategy_id: uuid.UUID, version: int, db: Session = Depends(get_db)) -> StrategyVersionRow:
    return _get_version(db, strategy_id, version)
