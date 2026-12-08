# Ручная проверка Task Tracker через curl (сервис запущен: docker compose up -d --wait)

# Создать задачу, показать статус и заголовки ответа
curl -i -X POST localhost:8000/v1/tasks \
  -H 'Content-Type: application/json' \
  -H 'X-Request-ID: demo-42' \
  -d '{"title": "Проверить curl", "priority": "high"}'

# Время ответа без тела
curl -s -o /dev/null -w '%{http_code} %{time_total}s\n' localhost:8000/v1/tasks

# В скриптах и CI: -f даёт ненулевой код выхода на 4xx/5xx
curl -fsS localhost:8000/readyz

# gRPC: то же самое через grpcurl (нужен reflection или .proto)
# grpcurl -plaintext -d '{"task_id": 1}' localhost:50051 tasks.TaskService/GetTask
