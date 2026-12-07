"""Логи в JSON, request id и метрики Prometheus."""

import json
import logging
import time
import uuid
from contextvars import ContextVar

from fastapi import Request
from opentelemetry import trace
from prometheus_client import Counter, Histogram

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

REQUESTS = Counter(
    "http_requests_total", "Число HTTP-запросов", ["method", "route", "status"]
)
LATENCY = Histogram(
    "http_request_duration_seconds", "Время обработки запроса", ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5),
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        span = trace.get_current_span().get_span_context()
        if span.is_valid:  # связываем строку лога с трассой в Jaeger
            data["trace_id"] = format(span.trace_id, "032x")
        for key in ("method", "route", "status", "duration_ms", "task_id", "error"):
            if hasattr(record, key):
                data[key] = getattr(record, key)
        return json.dumps(data, ensure_ascii=False)


def setup_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)


logger = logging.getLogger("task-tracker")


async def observe(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    request_id_var.set(request_id)
    start = time.perf_counter()
    status = 500  # если обработчик упал с исключением, считаем запрос как 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        elapsed = time.perf_counter() - start
        # Шаблон пути, а не сам путь: /v1/tasks/{task_id}, иначе рядов метрик будет столько, сколько id.
        route = getattr(request.scope.get("route"), "path", "unmatched")
        REQUESTS.labels(request.method, route, status).inc()
        LATENCY.labels(request.method, route).observe(elapsed)
        logger.info("request", extra={"method": request.method, "route": route, "status": status,
                                      "duration_ms": round(elapsed * 1000, 2)})
