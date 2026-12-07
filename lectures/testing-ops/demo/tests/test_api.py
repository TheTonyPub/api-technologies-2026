"""Интеграционные тесты: настоящий FastAPI-приложение, запросы через TestClient (httpx)."""

import pytest


def test_create_and_get(client):
    created = client.post("/v1/tasks", json={"title": "Написать тесты", "estimate_hours": 2})
    assert created.status_code == 201
    task_id = created.json()["task_id"]

    got = client.get(f"/v1/tasks/{task_id}")
    assert got.status_code == 200
    assert got.json()["title"] == "Написать тесты"
    assert got.headers["X-Request-ID"]


def test_unknown_task_is_404(client):
    resp = client.get("/v1/tasks/999")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Task 999 not found"}


@pytest.mark.parametrize("body", [
    {},                                        # нет title
    {"title": "ab"},                           # короче 3 символов
    {"title": "Задача", "estimate_hours": 0},  # gt=0
    {"title": "Задача", "priority": "urgent"}, # нет такого enum
])
def test_invalid_body_is_422(client, body):
    assert client.post("/v1/tasks", json=body).status_code == 422


def test_request_id_is_propagated(client):
    resp = client.get("/healthz", headers={"X-Request-ID": "abc-123"})
    assert resp.headers["X-Request-ID"] == "abc-123"
