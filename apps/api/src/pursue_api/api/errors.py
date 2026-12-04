"""Consistent HTTP error handling aligned with shared contracts."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from pursue_api.core.exceptions import PursueError
from pursue_api.core.logging import request_id_ctx

logger = logging.getLogger("pursue_api.api.errors")

_HTTP_CODE_MAP: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    500: "internal_error",
    501: "not_implemented",
    503: "service_unavailable",
}


def _current_request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None) or request_id_ctx.get()


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str | None,
    details: list[dict[str, Any]] | dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id,
                "details": details,
            }
        },
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach consistent exception handlers to the FastAPI application."""

    @app.exception_handler(PursueError)
    async def handle_pursue_error(request: Request, exc: PursueError) -> JSONResponse:
        request_id = _current_request_id(request)
        logger.warning(
            "Handled application error.",
            extra={
                "error_code": exc.code,
                "status_code": exc.status_code,
                "path": request.url.path,
            },
        )
        return _error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            request_id=request_id,
            details=exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = _current_request_id(request)
        # Only expose structural location/type/message; never echo raw input values.
        sanitized_issues = [
            {
                "location": ".".join(str(part) for part in err.get("loc", ())),
                "message": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        logger.warning(
            "Request validation failed.",
            extra={
                "error_code": "validation_error",
                "issue_count": len(sanitized_issues),
                "path": request.url.path,
            },
        )
        return _error_response(
            status_code=422,
            code="validation_error",
            message="Request validation failed.",
            request_id=request_id,
            details=sanitized_issues,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        request_id = _current_request_id(request)
        code = _HTTP_CODE_MAP.get(exc.status_code, f"http_{exc.status_code}")
        message = str(exc.detail) if exc.detail else "HTTP error."
        logger.warning(
            "HTTP exception returned.",
            extra={
                "error_code": code,
                "status_code": exc.status_code,
                "path": request.url.path,
            },
        )
        return _error_response(
            status_code=exc.status_code,
            code=code,
            message=message,
            request_id=request_id,
            details=None,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = _current_request_id(request)
        logger.error(
            "Unhandled internal error.",
            extra={
                "error_type": type(exc).__name__,
                "path": request.url.path,
                "request_id": request_id,
            },
        )
        return _error_response(
            status_code=500,
            code="internal_error",
            message="An unexpected internal error occurred.",
            request_id=request_id,
            details=None,
        )
