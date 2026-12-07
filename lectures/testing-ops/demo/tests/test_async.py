"""То же самое асинхронно: httpx.AsyncClient ходит в приложение без сети через ASGITransport."""

import httpx
import pytest

from app.main import app
from app.storage import TaskRepo, get_repo


@pytest.mark.anyio
async def test_agenda_orders_by_priority():
    repo = TaskRepo()
    app.dependency_overrides[get_repo] = lambda: repo  # один repo на весь тест
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post("/v1/tasks", json={"title": "Почитать", "priority": "low"})
        await client.post("/v1/tasks", json={"title": "Сдать отчёт", "priority": "medium"})
        resp = await client.get("/v1/agenda")
    app.dependency_overrides.clear()
    assert [t["title"] for t in resp.json()] == ["Сдать отчёт", "Почитать"]


@pytest.fixture
def anyio_backend():
    return "asyncio"
