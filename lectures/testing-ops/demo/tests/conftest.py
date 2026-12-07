import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import TaskRepo, get_repo


@pytest.fixture
def repo() -> TaskRepo:
    return TaskRepo()  # чистое хранилище на каждый тест


@pytest.fixture
def client(repo: TaskRepo):
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
