"""Хранилище в памяти. В тестах подменяется через dependency_overrides."""

from itertools import count

from app.schemas import TaskResponse


class TaskRepo:
    def __init__(self) -> None:
        self.items: dict[int, TaskResponse] = {}
        self._ids = count(start=1)

    def next_id(self) -> int:
        return next(self._ids)

    def ping(self) -> bool:
        return True


_repo = TaskRepo()


def get_repo() -> TaskRepo:
    return _repo
