"""Every error leaves the server in one shape: {"error": {"code", "message", "details"}}."""

import logging
from collections.abc import Mapping, Sequence
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException

log = logging.getLogger("app")


class FieldProblem(BaseModel):
    field: str
    message: str


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[FieldProblem] = []


class ErrorOut(BaseModel):
    error: ErrorBody


class ApiError(HTTPException):
    """An expected refusal. The code is for programs, the message is for people."""

    def __init__(
        self, status: int, code: str, message: str, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(status, message, headers)
        self.code = code


def forbidden(message: str = "Your role does not allow this") -> ApiError:
    return ApiError(403, "forbidden", message)


def not_found(what: str) -> ApiError:
    return ApiError(404, "not_found", f"{what} not found")


def unauthorized(code: str = "not_signed_in", message: str = "Sign in first") -> ApiError:
    return ApiError(401, code, message, {"WWW-Authenticate": "Bearer"})


def error_response(
    status: int,
    code: str,
    message: str,
    details: Sequence[FieldProblem] = (),
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ErrorOut(error=ErrorBody(code=code, message=message, details=list(details)))
    return JSONResponse(body.model_dump(), status, headers)


def install(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def refused(_: Request, error: HTTPException) -> JSONResponse:
        code = error.code if isinstance(error, ApiError) else HTTPStatus(error.status_code).name.lower()
        return error_response(error.status_code, code, str(error.detail), headers=error.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        # The rejected value is not repeated: it may be a password.
        details = [
            FieldProblem(field=".".join(str(part) for part in item["loc"][1:]), message=item["msg"])
            for item in error.errors()
        ]
        return error_response(422, "invalid_data", "Check the data you sent", details)

    @app.exception_handler(DBAPIError)
    async def database_failed(request: Request, error: DBAPIError) -> JSONResponse:
        # Lost connection, deadlock and lock timeout pass by themselves. The rest is a mistake in the code.
        state = getattr(error.orig, "sqlstate", None) or ""
        if error.connection_invalidated or state[:2] in {"08", "40", "53", "55", "57"}:
            return await unavailable(request, error)
        raise error

    @app.exception_handler(PoolTimeout)
    @app.exception_handler(OSError)
    async def unavailable(request: Request, error: Exception) -> JSONResponse:
        log.error(
            "Database is unavailable: %s, request %s", type(error).__name__, request.scope.get("request_id")
        )
        return error_response(
            503, "try_later", "The service is busy, try again in a few seconds", headers={"Retry-After": "5"}
        )
