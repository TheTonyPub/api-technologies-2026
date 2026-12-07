"""Клиент внешнего сервиса уведомлений: в тестах его ответы подменяет respx."""

import logging
import os

import httpx

logger = logging.getLogger("task-tracker")
NOTIFY_URL = os.getenv("NOTIFY_URL", "http://notify:8080")

# Один клиент на весь процесс. Создавать AsyncClient на каждый запрос дорого:
# каждый раз заново читаются корневые сертификаты (профилировщик показал ~75% времени вызова).
_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=NOTIFY_URL, timeout=2.0)
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def notify_high_priority(task_id: int, title: str) -> bool:
    """Шлём уведомление. Сбой внешнего сервиса не должен ронять создание задачи."""
    try:
        resp = await get_client().post("/v1/messages", json={"task_id": task_id, "text": title})
        resp.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        logger.warning("notify failed", extra={"task_id": task_id, "error": repr(exc)})
        return False
