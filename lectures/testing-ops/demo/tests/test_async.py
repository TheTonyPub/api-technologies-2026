"""То же самое асинхронно: httpx.AsyncClient ходит в приложение без сети через ASGITransport."""

import httpx
import pytest

from app.main import app
from app.storage import get_repo

LOW = {"title": "Почитать", "priority": "low"}
MEDIUM = {"title": "Сдать отчёт", "priority": "medium"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_agenda_orders_by_priority(repo):
    app.dependency_overrides[get_repo] = lambda: repo  # один repo на весь тест
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport,
                                 base_url="http://test") as client:
        await client.post("/v1/tasks", json=LOW)
        await client.post("/v1/tasks", json=MEDIUM)
        resp = await client.get("/v1/agenda")
    app.dependency_overrides.clear()
    priorities = [t["priority"] for t in resp.json()]
    assert priorities == ["medium", "low"]
