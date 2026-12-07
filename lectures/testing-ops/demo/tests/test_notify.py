"""Внешний сервис уведомлений подменяем на уровне HTTP с помощью respx."""

import json

import httpx
import respx


@respx.mock
def test_high_priority_sends_notification(client):
    route = respx.post("http://notify:8080/v1/messages").mock(return_value=httpx.Response(202))
    resp = client.post("/v1/tasks", json={"title": "Срочно", "priority": "high"})
    assert resp.status_code == 201
    assert route.called
    assert json.loads(route.calls.last.request.content) == {"task_id": 1, "text": "Срочно"}


@respx.mock
def test_notify_down_does_not_break_create(client):
    respx.post("http://notify:8080/v1/messages").mock(side_effect=httpx.ConnectTimeout("timeout"))
    resp = client.post("/v1/tasks", json={"title": "Срочно", "priority": "high"})
    assert resp.status_code == 201  # задача создана, сбой только в логах
