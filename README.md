# Anti-fraud API services

## Запуск
```bash
cp .env.example .env
docker compose up --build -d
```
Заполните ключ команды и реквизиты MinIO в `.env`. Модель должна быть загружена в bucket/object из `MODEL_BUCKET` и `MODEL_OBJECT`.

## Порты
| Сервис | Адрес |
|---|---|
| Gateway | http://localhost:8002 |
| ML REST | http://localhost:8001 |
| Кабинет аналитика | http://localhost:8080 |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000 |
| MinIO | http://localhost:9000 / http://localhost:9001 |

Учебные реквизиты Grafana по умолчанию: admin / admin. Для реального развёртывания задайте свой `GRAFANA_PASSWORD`.

## Бонус: интерфейс аналитика (до 2 баллов)
Откройте http://localhost:8080. Кабинет запрашивает список моделей через `GET /v1/models` и отправляет признаки операции через `POST /v1/inference/check` согласно `contracts/front-api/openapi.yaml`. Ответ показывает ML score и классификацию. Финальное решение принимает отдельный сервис Decision.

## Бонус: наблюдаемость (до 2 баллов)
Prometheus собирает метрики Gateway и ML REST каждые 15 секунд. Grafana автоматически подключает Prometheus и загружает дашборд Anti-fraud observability.
- Gateway `/metrics`: количество HTTP-запросов по маршрутам и статусам, длительность запросов и число запросов в обработке.
- ML REST `/metrics`: состояние загрузки модели.
- Gateway сохраняет входящий `X-Request-Id` или создаёт UUID, возвращает его в HTTP-ответе, пишет в лог и передаёт в gRPC metadata при вызове ML.
- ML gRPC записывает тот же ID в лог.

Проверка:
```bash
curl -i -H 'X-Request-Id: demo-123' http://localhost:8002/health
curl http://localhost:8002/metrics
```

## SLA Gateway
Скрипт `services/gateway/app/bench_p95.py`: 5 прогревочных запросов, затем 1 000 запросов с concurrency=2. Требование — p95 не более 100 мс. Порт хоста — 8002, внутренний порт Compose — 8000.


### Результаты замера SLA (ранее выполненный прогон)

| Метрика | Значение | Требование | Статус |
|---|---:|---:|---|
| Запросы | 1 000, concurrency=2 | 1 000 | OK |
| Успешные / ошибки | 1 000 / 0 | 0 ошибок | OK |
| Пропускная способность | 32.9 RPS | — | — |
| Среднее время | 60.65 мс | — | — |
| p50 | 57.94 мс | — | — |
| p95 | 74.48 мс | не более 100 мс | PASS |
| p99 | 90.72 мс | — | — |

Эти цифры относятся к ранее выполненному прогону и не являются новым запуском после добавления мониторинга.
