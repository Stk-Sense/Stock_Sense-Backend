"""HTTP client for fetching immutable strategy versions from the Strategy Service."""

import uuid
from dataclasses import dataclass
from typing import Any, Optional

import httpx
from fastapi import status

from app.config import settings
from common.errors import AppError, ErrorCode
from common.logging import get_correlation_id


@dataclass(frozen=True)
class ResolvedStrategy:
    name: str
    version: int
    definition: dict[str, Any]


class StrategyClient:
    def __init__(
        self,
        base_url: str = settings.STRATEGY_SERVICE_URL,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._client = httpx.Client(base_url=base_url, timeout=5.0, transport=transport)

    def _get(self, path: str) -> dict[str, Any]:
        headers = {"X-Correlation-ID": get_correlation_id() or str(uuid.uuid4())}
        try:
            response = self._client.get(path, headers=headers)
        except httpx.HTTPError as exc:
            raise AppError(
                message="Strategy service is unavailable",
                code=ErrorCode.SERVICE_UNAVAILABLE,
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            ) from exc
        if response.status_code == status.HTTP_404_NOT_FOUND:
            raise AppError(
                message=response.json()["error"]["message"],
                code=ErrorCode.NOT_FOUND,
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if response.is_error:
            raise AppError(
                message=f"Strategy service returned HTTP {response.status_code}",
                code=ErrorCode.SERVICE_UNAVAILABLE,
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return response.json()

    def resolve(self, strategy_id: uuid.UUID, version: Optional[int]) -> ResolvedStrategy:
        strategy = self._get(f"/v1/strategies/{strategy_id}")
        if version is None:
            return ResolvedStrategy(strategy["name"], strategy["latest_version"], strategy["definition"])
        pinned = self._get(f"/v1/strategies/{strategy_id}/versions/{version}")
        return ResolvedStrategy(strategy["name"], pinned["version"], pinned["definition"])


def get_strategy_client() -> StrategyClient:
    return StrategyClient()
