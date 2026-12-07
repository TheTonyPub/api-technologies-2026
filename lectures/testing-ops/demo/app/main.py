"""Task Tracker с тестами, метриками, health-check и трассировкой.

Запуск: uvicorn app.main:app --reload
"""

import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app import logic, notifier
from app.observability import observe, setup_logging
from app.schemas import ErrorResponse, Priority, TaskCreate, TaskResponse, TaskUpdate
from app.storage import TaskRepo, get_repo

setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await notifier.close_client()  # закрываем общий HTTP-клиент при остановке


app = FastAPI(title="Task Tracker", version="0.8.0", lifespan=lifespan)
app.middleware("http")(observe)

if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
    # Трассировка включается, только если задан адрес коллектора.
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": "task-tracker"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz,metrics")
    HTTPXClientInstrumentor().instrument()

Repo = Annotated[TaskRepo, Depends(get_repo)]
TaskId = Annotated[int, Path(ge=1)]
NOT_FOUND = {404: {"model": ErrorResponse, "description": "Задача не найдена"}}
BAD_JSON = {400: {"model": ErrorResponse, "description": "Тело запроса — не JSON"}}


def get_or_404(repo: TaskRepo, task_id: int) -> TaskResponse:
    task = repo.items.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    return task


@app.get("/healthz", tags=["system"])
async def liveness() -> dict:
    """Процесс жив и отвечает."""
    return {"status": "ok"}


@app.get("/readyz", tags=["system"], responses={503: {"model": ErrorResponse}})
async def readiness(repo: Repo) -> dict:
    """Готов принимать трафик: зависимости доступны."""
    if not repo.ping():
        raise HTTPException(status_code=503, detail="storage unavailable")
    return {"status": "ready"}


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/tasks", response_model=TaskResponse, status_code=201,
          responses=BAD_JSON, tags=["tasks"])
async def create_task(payload: TaskCreate, repo: Repo) -> TaskResponse:
    task = TaskResponse(task_id=repo.next_id(), created_at=datetime.now(timezone.utc), **payload.model_dump())
    repo.items[task.task_id] = task
    if task.priority == Priority.HIGH:
        await notifier.notify_high_priority(task.task_id, task.title)
    return task


@app.get("/v1/tasks", response_model=list[TaskResponse], tags=["tasks"])
async def list_tasks(
    repo: Repo,
    done: Optional[bool] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[TaskResponse]:
    result = list(repo.items.values())
    if done is not None:
        result = [t for t in result if t.done == done]
    return result[:limit]


@app.get("/v1/agenda", response_model=list[TaskResponse], tags=["tasks"])
async def today(repo: Repo) -> list[TaskResponse]:
    return logic.sort_for_today(list(repo.items.values()))


@app.get("/v1/tasks/{task_id}", response_model=TaskResponse, responses=NOT_FOUND, tags=["tasks"])
async def get_task(task_id: TaskId, repo: Repo) -> TaskResponse:
    return get_or_404(repo, task_id)


@app.put("/v1/tasks/{task_id}", response_model=TaskResponse,
         responses=NOT_FOUND | BAD_JSON, tags=["tasks"])
async def update_task(task_id: TaskId, payload: TaskUpdate, repo: Repo) -> TaskResponse:
    task = get_or_404(repo, task_id)
    updated = task.model_copy(update=payload.model_dump(exclude_none=True))
    repo.items[task_id] = updated
    return updated


@app.delete("/v1/tasks/{task_id}", status_code=204, response_model=None,
            responses=NOT_FOUND, tags=["tasks"])
async def delete_task(task_id: TaskId, repo: Repo) -> None:
    get_or_404(repo, task_id)
    del repo.items[task_id]
