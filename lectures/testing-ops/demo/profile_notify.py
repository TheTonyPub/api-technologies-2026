"""Профилирование вызова внешнего сервиса, как на лекции.

    pip install pyinstrument
    python profile_notify.py

Сервис уведомлений подменён respx, поэтому сеть не нужна. Скрипт делает 20 вызовов
notify_high_priority и печатает дерево вызовов pyinstrument. Чтобы увидеть картину
«до исправления», создавайте httpx.AsyncClient внутри notify_high_priority на каждый вызов.
"""

import asyncio

import httpx
import respx
from pyinstrument import Profiler

from app.notifier import NOTIFY_URL, close_client, notify_high_priority


async def main() -> None:
    with respx.mock:
        respx.post(f"{NOTIFY_URL}/v1/messages").mock(return_value=httpx.Response(202))
        profiler = Profiler(async_mode="enabled")
        with profiler:
            for i in range(20):
                await notify_high_priority(i, "Срочно")
        await close_client()
    print(profiler.output_text(unicode=True, color=False, show_all=False))


if __name__ == "__main__":
    asyncio.run(main())
