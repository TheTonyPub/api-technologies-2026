"""Клиент внешнего сервиса уведомлений: в тестах его ответы подменяет respx."""

import logging
import os

import httpx

logger = logging.getLogger("task-tracker")
NOTIFY_URL = os.getenv("NOTIFY_URL", "http://notify:8080")


async def notify_high_priority(task_id: int, title: str) -> bool:
    """Шлём уведомление. Сбой внешнего сервиса не должен ронять создание задачи."""
    try:
        async with httpx.AsyncClient(base_url=NOTIFY_URL, timeout=2.0) as client:
            resp = await client.post("/v1/messages", json={"task_id": task_id, "text": title})
            resp.raise_for_status()
            return True
    except httpx.HTTPError as exc:
        logger.warning("notify failed", extra={"task_id": task_id, "error": repr(exc)})
        return False
