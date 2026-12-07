"""Нагрузочный тест: locust -f locustfile.py --host http://localhost:8000"""

import random

from locust import HttpUser, between, task


class TrackerUser(HttpUser):
    wait_time = between(0.5, 2)  # пауза «пользователя» между действиями

    def on_start(self):
        resp = self.client.post("/v1/tasks", json={"title": "Нагрузка", "estimate_hours": 1.5})
        self.task_id = resp.json()["task_id"]

    @task(5)  # чтение в 5 раз чаще записи
    def list_tasks(self):
        self.client.get("/v1/tasks?limit=20")

    @task(2)
    def get_task(self):
        self.client.get(f"/v1/tasks/{self.task_id}", name="/v1/tasks/{id}")

    @task(1)
    def create_task(self):
        self.client.post("/v1/tasks", json={"title": f"Задача {random.randint(1, 10**6)}"})
