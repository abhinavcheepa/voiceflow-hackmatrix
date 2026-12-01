import logging
import time
import uuid
from typing import Callable
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger("voice_core")


class StructuredLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:12]}"
        correlation_id = request.headers.get("X-Correlation-ID") or request_id
        
        request.state.request_id = request_id
        request.state.correlation_id = correlation_id
        
        start_time = time.perf_counter()
        
        response = await call_next(request)
        
        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Correlation-ID"] = correlation_id
        
        # Structured log
        logger.info(
            f'{{"request_id": "{request_id}", "correlation_id": "{correlation_id}", '
            f'"method": "{request.method}", "path": "{request.url.path}", '
            f'"status_code": {response.status_code}, "duration_ms": {duration_ms}}}'
        )
        return response

