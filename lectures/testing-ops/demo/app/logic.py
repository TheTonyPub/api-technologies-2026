"""Чистая бизнес-логика без HTTP: её проверяют модульные тесты."""

from app.schemas import Priority, TaskResponse

PRIORITY_WEIGHT = {Priority.HIGH: 3, Priority.MEDIUM: 2, Priority.LOW: 1}


def workload_hours(tasks: list[TaskResponse]) -> float:
    """Сколько часов осталось по незакрытым задачам."""
    return round(sum(t.estimate_hours for t in tasks if not t.done), 2)


def sort_for_today(tasks: list[TaskResponse]) -> list[TaskResponse]:
    """Сначала важные, внутри приоритета — короткие."""
    open_tasks = [t for t in tasks if not t.done]
    return sorted(open_tasks, key=lambda t: (-PRIORITY_WEIGHT[t.priority], t.estimate_hours))
