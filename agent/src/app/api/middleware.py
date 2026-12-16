from __future__ import annotations

import time
from collections import defaultdict, deque
from threading import Lock

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.observability import get_observability
from app.settings import get_settings


class RequestObservabilityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            get_observability().record(
                "http.request",
                status="ok" if status_code < 500 else "error",
                duration_ms=duration_ms,
                measures={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                },
            )


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        max_bytes = get_settings().max_request_bytes
        length = request.headers.get("content-length")
        if length is not None and int(length) > max_bytes:
            return JSONResponse(status_code=413, content={"detail": "Request body too large"})
        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app) -> None:
        super().__init__(app)
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    async def dispatch(self, request: Request, call_next) -> Response:
        limit = get_settings().rate_limit_per_minute
        key = request.client.host if request.client else "local"
        now = time.time()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= limit:
                return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded"})
            q.append(now)
        return await call_next(request)
