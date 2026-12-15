"""Stable API error shape: {"error": {"code", "message", "details"}}."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    """`location` (the offending field or path) and `retryable` are optional: an error that sets them carries them in
    its envelope, every other error keeps the three-field shape."""

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None, *,
                 location: str | None = None, retryable: bool | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}
        self.location = location
        self.retryable = retryable

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message, "details": self.details}
        if self.location is not None:
            out["location"] = self.location
        if self.retryable is not None:
            out["retryable"] = self.retryable
        return {"error": out}

    def to_response(self) -> JSONResponse:
        return JSONResponse(status_code=self.status, content=self.body())


# Stable error codes (DESIGN §13)
DOCUMENT_VERSION_CONFLICT = "DOCUMENT_VERSION_CONFLICT"
SESSION_BUSY = "SESSION_BUSY"
SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
PROVIDER_AUTH_REQUIRED = "PROVIDER_AUTH_REQUIRED"
PREVIEW_UNAVAILABLE = "PREVIEW_UNAVAILABLE"
TERMINAL_GONE = "TERMINAL_GONE"
IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
INVALID_ANCHOR = "INVALID_ANCHOR"


def bad_request(message: str, code: str = "BAD_REQUEST", **details: Any) -> ApiError:
    return ApiError(400, code, message, details)


def not_found(message: str, code: str = "NOT_FOUND", **details: Any) -> ApiError:
    return ApiError(404, code, message, details)


def conflict(code: str, message: str, **details: Any) -> ApiError:
    return ApiError(409, code, message, details)


def unauthorized(message: str = "Authentication required") -> ApiError:
    return ApiError(401, "UNAUTHENTICATED", message)


def forbidden(message: str, code: str = "FORBIDDEN") -> ApiError:
    return ApiError(403, code, message)


async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
    return exc.to_response()


async def unexpected_error_handler(_: Request, exc: Exception) -> JSONResponse:
    # Never leak stack traces to the client; the server log has the traceback.
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "INTERNAL_ERROR", "message": "Unexpected server error", "details": {}}},
    )
