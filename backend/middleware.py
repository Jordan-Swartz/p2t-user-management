"""
backend/middleware.py
---------------------

Per-request context: request ID, one structured log line per request, and the
safe 503/500 for exceptions that escape a route.

Installed by create_app() (backend/main.py) as the outermost app middleware.
Written as plain ASGI (not BaseHTTPMiddleware) so exceptions and the response
start message can be observed directly.

Flow:
  request arrives
        |
        v   1. generate a server-side request ID (client-supplied IDs are
        |      ignored) and store it in request_id_var for log lines
        |
        v   2. call the app; add X-Request-ID to the response headers
        |
        v   3. exception escaped? log type + code locations only (no message)
        |      and send a generic body with the request ID:
        |        database unreachable (errors.is_database_unavailable) -> 503
        |        {"detail": "Service temporarily unavailable"}
        |        anything else -> 500 {"detail": "Internal server error"}
        |      never re-raise, so Uvicorn/Starlette never print their own
        |      full traceback with values in it
        |
        v   4. always log: method, route template (not the raw path or query),
        |      status and duration
  response sent
"""

import logging
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.errors import SERVICE_UNAVAILABLE_DETAIL, is_database_unavailable
from backend.logging_config import describe_exception, request_id_var

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"
# logged instead of the raw path when no route matched (e.g. a 404 probe)
UNMATCHED_ROUTE = "<unmatched>"
# generic bodies: they never say more than the status code does
INTERNAL_ERROR_BODY = {"detail": "Internal server error"}
DATABASE_UNAVAILABLE_BODY = {"detail": SERVICE_UNAVAILABLE_DETAIL}


class RequestContextMiddleware:
    """ASGI middleware adding request IDs, request logs and the safe 503/500 responses."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the inner ASGI app."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI connection; only HTTP requests get request context."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # 1. server-generated ID, visible to every log line in this request
        request_id = uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        response = {"status": 500, "started": False}

        async def send_with_request_id(message: Message) -> None:
            """helper: stamp X-Request-ID on the response and remember its status."""
            if message["type"] == "http.response.start":
                response["status"] = message["status"]
                response["started"] = True
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            # 2.
            await self.app(scope, receive, send_with_request_id)
        except Exception as exc:
            # 3. sanitized diagnostics, generic body; 503 only for a database
            #    that cannot be reached, so clients know a retry may succeed
            if is_database_unavailable(exc):
                message, status_code, body = "database unavailable", 503, DATABASE_UNAVAILABLE_BODY
            else:
                message, status_code, body = "unhandled exception", 500, INTERNAL_ERROR_BODY
            logger.error(message, extra={"fields": describe_exception(exc)})
            if not response["started"]:
                error_response = JSONResponse(status_code=status_code, content=body)
                await error_response(scope, receive, send_with_request_id)
        finally:
            # 4. one line per request; the route template never contains values
            route = scope.get("route")
            logger.info(
                "request completed",
                extra={
                    "fields": {
                        "method": scope["method"],
                        "route": getattr(route, "path", None) or UNMATCHED_ROUTE,
                        "status": response["status"],
                        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                    }
                },
            )
            request_id_var.reset(token)
