"""Strategy Service application."""

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import APIRouter, FastAPI

from app.api.health import router as health_router
from app.api.strategies import router as strategies_router
from app.config import settings
from app.db import init_db
from common.app import install_error_handlers
from common.logging import configure_logging, get_logger
from common.middleware import CorrelationIdMiddleware

configure_logging(settings.LOG_LEVEL)
logger = get_logger("main")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    try:
        init_db()
    except Exception as exc:
        # /v1/ready reports the outage; the process stays up so it can recover.
        logger.warning(f"Database initialization failed: {exc}")
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="StockSense Strategy Service",
        description="Indicator catalog, rule DSL validation and immutable strategy versioning",
        version="1.0.0",
        openapi_url="/v1/openapi.json",
        docs_url="/v1/docs",
        redoc_url="/v1/redoc",
        lifespan=lifespan,
    )
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)

    api = APIRouter(prefix="/v1")
    api.include_router(health_router)
    api.include_router(strategies_router)
    app.include_router(api)
    return app


app = create_app()
