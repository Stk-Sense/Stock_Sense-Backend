"""FastAPI wiring shared by services: the standard error envelope."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from common.errors import AppError, ErrorCode, ErrorDetail, ErrorResponse
from common.logging import get_correlation_id, get_logger

logger = get_logger("errors")


def _envelope(status_code: int, detail: ErrorDetail) -> JSONResponse:
    body = ErrorResponse(error=detail, correlation_id=get_correlation_id())
    return JSONResponse(status_code=status_code, content=body.model_dump(mode="json"))


def install_error_handlers(app: FastAPI) -> None:
    """Render every failure as an ``ErrorResponse`` so clients handle one error shape."""

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        detail = ErrorDetail(code=exc.code, message=exc.message, details=exc.details or None)
        return _envelope(exc.status_code, detail)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        issues = [
            {"path": ".".join(str(part) for part in err["loc"]), "message": err["msg"]}
            for err in exc.errors()
        ]
        detail = ErrorDetail(
            code=ErrorCode.INVALID_INPUT,
            message="Request validation failed",
            details={"issues": issues},
        )
        return _envelope(422, detail)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.exception(f"Unhandled server exception: {exc}")
        detail = ErrorDetail(code=ErrorCode.INTERNAL_ERROR, message="An unexpected internal error occurred")
        return _envelope(500, detail)
