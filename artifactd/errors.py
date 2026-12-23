"""API error type + JSON envelope helpers shared by both apps."""

from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse

STATUS = {
    "invalid": 400,
    "unauthorized": 401,
    "forbidden": 403,
    "not_found": 404,
    "conflict": 409,
    "payload_too_large": 413,
    "rate_limited": 429,
    "quota_exceeded": 429,
    "unavailable": 503,
    "internal": 500,
}


class ApiError(Exception):
    def __init__(self, code: str, message: str, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status or STATUS.get(code, 400)


def error_body(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def error_response(err: ApiError | Exception) -> JSONResponse:
    if isinstance(err, ApiError):
        return JSONResponse(error_body(err.code, err.message), status_code=err.status)
    return JSONResponse(error_body("internal", "internal server error"), status_code=500)


def error_dict(err: ApiError) -> dict[str, Any]:
    return error_body(err.code, err.message)
