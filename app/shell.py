"""The outer layer: request number, size limit, security headers and an answer for errors nobody expected."""

import logging
import secrets

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import ApiError, error_response

log = logging.getLogger("app")

MAX_BODY = 64 * 1024

_OWN_FILES = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
# Swagger UI of FastAPI loads its files from a CDN and starts with a script in the page.
_SWAGGER = (
    "default-src 'none'; script-src https://cdn.jsdelivr.net 'unsafe-inline'; connect-src 'self'; "
    "style-src https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' data: https://fastapi.tiangolo.com; "
    "base-uri 'none'; frame-ancestors 'none'"
)


class Shell:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = scope["request_id"] = secrets.token_hex(8)
        path: str = scope["path"]
        started = False
        received = 0

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Content-Security-Policy"] = _SWAGGER if path == "/docs" else _OWN_FILES
                headers["Cache-Control"] = "no-store" if path.startswith("/api") else "no-cache"
            await send(message)

        async def receive_with_limit() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_BODY:
                raise _too_large()
            return message

        length = Headers(scope=scope).get("content-length", "0")
        if length.isdecimal() and int(length) > MAX_BODY:
            refusal = _too_large()
            await error_response(413, refusal.code, refusal.detail)(scope, receive, send_with_headers)
            return
        try:
            await self.app(scope, receive_with_limit, send_with_headers)
        except Exception:
            log.exception("Request %s failed: %s %s", request_id, scope["method"], path)
            if started:
                raise
            text = f"Something went wrong on the server, request {request_id}"
            await error_response(500, "server_error", text)(scope, receive, send_with_headers)


def _too_large() -> ApiError:
    return ApiError(413, "too_large", "The request is too large")
