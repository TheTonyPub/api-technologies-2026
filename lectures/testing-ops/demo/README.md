# Task Tracker: тесты, контракт, контейнеры, метрики

Учебный сервис к лекции «Тестирование, документация, профилирование, мониторинг и контейнеризация». Это тот же Task Tracker, что в лекции по FastAPI, но с тем, что нужно для эксплуатации: тестами, контрактом OpenAPI в репозитории, Docker-образом, health-check, JSON-логами, метриками Prometheus и трассировкой OpenTelemetry.

## Быстрый старт

```bash
docker compose up -d --build --wait     # api, prometheus, jaeger
curl -s localhost:8000/readyz           # {"status":"ready"}
```

| Что | Адрес |
|---|---|
| API и Swagger UI | http://localhost:8000/docs |
| Метрики | http://localhost:8000/metrics |
| Prometheus | http://localhost:9090 |
| Jaeger (трассы) | http://localhost:16686 |

Остановить и удалить данные: `docker compose down -v`.

## Конфигурация

| Переменная | По умолчанию | Зачем |
|---|---|---|
| `NOTIFY_URL` | `http://notify:8080` | адрес сервиса уведомлений; если он недоступен, задачи всё равно создаются |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | не задана | адрес OTLP-коллектора; без неё трассировка выключена |

## Разработка и тесты

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
pytest -q                                   # модульные, интеграционные, контрактные
locust -f locustfile.py --host http://localhost:8000   # нагрузка, UI на :8089
python export_openapi.py > openapi.json     # обновить контракт после изменения API
```

| Файл | Что проверяет |
|---|---|
| `tests/test_logic.py` | чистые функции, без HTTP |
| `tests/test_api.py` | эндпоинты через `TestClient`, коды 201/404/422 |
| `tests/test_async.py` | то же через `httpx.AsyncClient` и `ASGITransport` |
| `tests/test_notify.py` | внешний сервис подменён `respx` |
| `tests/test_contract.py` | Schemathesis генерирует запросы из OpenAPI |

Пример пайплайна CI: [`ci/github-actions.yml`](ci/github-actions.yml).

Ещё:
- коллекция Postman с тестами запросов: [`postman/task-tracker.postman_collection.json`](postman/task-tracker.postman_collection.json), импортируется в Postman, Insomnia и Bruno;
- профиль вызова внешнего сервиса: `pip install pyinstrument && python profile_notify.py`.

## Эксплуатация

- `GET /healthz` — процесс жив (liveness). `GET /readyz` — готов принимать трафик (readiness), 503 если хранилище недоступно.
- Логи — JSON в stdout, у каждой строки есть `request_id` (из заголовка `X-Request-ID` или новый) и `trace_id`, если включена трассировка.
- Метрики: `http_requests_total{method,route,status}` и гистограмма `http_request_duration_seconds{method,route}`.
- Запросы для дашборда: [`ops/queries.promql`](ops/queries.promql). Правила алертов: [`ops/alerts.yml`](ops/alerts.yml), их видно в Prometheus на вкладке Alerts.

### Runbook: растёт доля 5xx

1. Prometheus: `sum by (route) (rate(http_requests_total{status=~"5.."}[5m]))` — какой эндпоинт.
2. Логи: `docker compose logs api | grep '"status": 5'` — взять `trace_id` любой ошибки.
3. Jaeger: найти трассу по `trace_id`, посмотреть, какой span упал или тормозит.
4. Если причина в последнем релизе — откатить образ на предыдущий тег, потом разбираться.
