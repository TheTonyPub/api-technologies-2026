# Дарья · Схема БД, каталог и дневная история

## Что сделано

- `51c5957` · `history-loader` применяет SQL-миграции в порядке имён файлов и записывает их в `schema_migrations`. Транзакционная блокировка PostgreSQL защищает от одновременного применения миграций несколькими загрузчиками. Миграция `000_timescaledb.sql` включает расширение TimescaleDB.
- `9b5b91e` · `db/catalog.py` регистрирует ИС и серверы до импорта метрик. При наличии использует `hostname` и `isId` из Monitoring API. Если их нет, имя сервера берётся из `serverId`, а сервер попадает в ИС `is-monitoring`. Повторная регистрация сохраняет изменения оператора и статус удалённых серверов.
- `6d13f12` · `db/load_daily_metrics.py` выбирает общее окно из 365 полных суток UTC. Он проверяет диапазон дат и значения CPU, RAM и диска, сохраняет валидные точки пакетами и пропускает повторы по паре «сервер и день». Сбой отдельного сервера позволяет продолжить импорт для остальных.

## Как проверить

Выполните из корня репозитория.

```bash
python -m unittest discover -s tests -v
```

С настройками из README запустите только TimescaleDB и загрузчик истории.

```bash
docker compose up --build -d history-loader
docker compose wait history-loader
docker compose logs history-loader
```

Проверьте миграции, каталог и объём дневной истории. Затем повторите загрузку в том же временном окне и проверьте, что число уже сохранённых точек не удвоилось.

```bash
docker compose exec timescaledb sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT name FROM schema_migrations ORDER BY name; SELECT count(*) FROM servers WHERE deleted_at IS NULL; SELECT count(*) FROM server_daily_metrics;"'
docker compose run --rm history-loader
```
