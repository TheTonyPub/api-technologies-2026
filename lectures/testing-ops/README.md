# Лекция 8. Тестирование, документация, профилирование, мониторинг и контейнеризация

На слайдах в основном схемы и идеи, а весь код лежит здесь. Конспект лекции: [KONSPEKT.md](KONSPEKT.md).

Пример на всю лекцию — Task Tracker из лекции по FastAPI, доведённый до эксплуатации: тесты, контракт OpenAPI, Docker, CI, метрики, логи и трассы. Он лежит в [demo/](demo/), инструкция по запуску — в [demo/README.md](demo/README.md).

```bash
cd demo
docker compose up -d --build --wait   # api, Prometheus, Jaeger
pip install -r requirements-dev.txt
pytest -q
```

## Где код к каждой теме

| Тема лекции | Файлы |
|---|---|
| Ручная проверка: curl, grpcurl | [snippets/curl.sh](snippets/curl.sh) |
| Postman: тесты запросов, переменные, цепочки | [demo/postman/task-tracker.postman_collection.json](demo/postman/task-tracker.postman_collection.json) |
| Модульные тесты | [demo/tests/test_logic.py](demo/tests/test_logic.py) |
| Интеграционные тесты, `TestClient`, подмена зависимостей | [demo/tests/conftest.py](demo/tests/conftest.py), [demo/tests/test_api.py](demo/tests/test_api.py) |
| Асинхронные тесты на HTTPX | [demo/tests/test_async.py](demo/tests/test_async.py) |
| Подмена внешнего сервиса (respx), тест на отказ соседа | [demo/tests/test_notify.py](demo/tests/test_notify.py) |
| Тесты gRPC-сервиса | [snippets/grpc_tests_example.py](snippets/grpc_tests_example.py) |
| Нагрузка (Locust) | [demo/locustfile.py](demo/locustfile.py) |
| Тесты по контракту (Schemathesis) | [demo/tests/test_contract.py](demo/tests/test_contract.py) |
| Контракт в репозитории и его выгрузка | [demo/openapi.json](demo/openapi.json), [demo/export_openapi.py](demo/export_openapi.py) |
| Docker-образ | [demo/Dockerfile](demo/Dockerfile), [demo/.dockerignore](demo/.dockerignore) |
| Docker Compose: api, Prometheus, Jaeger | [demo/compose.yaml](demo/compose.yaml) |
| CI: тесты, контракт, oasdiff, smoke | [demo/ci/github-actions.yml](demo/ci/github-actions.yml) |
| pre-commit: линтеры перед коммитом | [demo/.pre-commit-config.yaml](demo/.pre-commit-config.yaml) |
| Health-check `/healthz` и `/readyz` | [demo/app/main.py](demo/app/main.py) |
| JSON-логи с `request_id` и `trace_id`, метрики RED | [demo/app/observability.py](demo/app/observability.py) |
| Запросы PromQL | [demo/ops/queries.promql](demo/ops/queries.promql) |
| Правила алертов | [demo/ops/alerts.yml](demo/ops/alerts.yml) |
| OpenTelemetry и трассировка | [demo/app/main.py](demo/app/main.py) |
| Профилирование | [demo/profile_notify.py](demo/profile_notify.py), исправление в [demo/app/notifier.py](demo/app/notifier.py) |
| README и runbook | [demo/README.md](demo/README.md) |

## Что посмотреть руками

- Swagger UI: http://localhost:8000/docs
- Метрики сервиса: http://localhost:8000/metrics
- Prometheus: http://localhost:9090, вкладка Alerts показывает правила из `ops/alerts.yml`
- Jaeger: http://localhost:16686, сервис `task-tracker`
- Нагрузка: `locust -f locustfile.py --host http://localhost:8000`, интерфейс на http://localhost:8089
- Профиль: `python profile_notify.py`
- Тесты по контракту против запущенного сервиса: `st run http://localhost:8000/openapi.json`
