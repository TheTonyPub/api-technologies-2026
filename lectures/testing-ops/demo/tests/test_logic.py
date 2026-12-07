"""Модульные тесты: чистые функции, без HTTP и без базы."""

from datetime import datetime

import pytest

from app.logic import sort_for_today, workload_hours
from app.schemas import TaskResponse, TaskUpdate


def make(task_id, priority="medium", hours=1.0, done=False):
    return TaskResponse(task_id=task_id, title=f"Задача {task_id}", priority=priority,
                        estimate_hours=hours, done=done, created_at=datetime(2026, 12, 1))


def test_workload_skips_done_tasks():
    tasks = [make(1, hours=2), make(2, hours=1.5), make(3, hours=8, done=True)]
    assert workload_hours(tasks) == 3.5


def test_sort_for_today_priority_then_short():
    tasks = [make(1, "low", 1), make(2, "high", 5), make(3, "high", 2)]
    assert [t.task_id for t in sort_for_today(tasks)] == [3, 2, 1]


def test_update_requires_any_field():
    with pytest.raises(ValueError):
        TaskUpdate()
