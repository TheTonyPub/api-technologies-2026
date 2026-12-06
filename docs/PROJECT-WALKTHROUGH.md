# Проект ДЗ 4 — как он работает и как всё проверить

Руководство для `homework/04-api-services` на коммите `1bc3faa`. В этой версии Redis участвует в работе. Изменения из `feature/disable-redis-cache` проверяются отдельно. Команды рассчитаны на PowerShell и выполняются из корня репозитория.

## 1. Как данные проходят через проект

```mermaid
flowchart LR
    SPARK["СПАРК · SOAP"] --> L["Loader"]
    L --> DB[("PostgreSQL · история SCD2")]
    DB --> E["Enrichment"]
    E <-->|"Проверка ИНН"| ABS["АБС · REST"]
    E --> S[("PostgreSQL · витрина")]
    E --> R[("Redis · карточки")]
    U["Клиент"] --> G["Gateway · Bearer"]
    G --> C["Client Info"]
    G --> GC["Group Companies"]
    G --> SC["Scoring"]
    R --> C
    S --> C
    S --> GC
    S --> SC
    SC -->|"gRPC"| ML["ML Model"]
    L --> O[("PostgreSQL · outbox")]
    O --> P["Publisher"]
    P --> K["Kafka · company.changes"]
    K --> PR["Processor"]
    PR --> A["Kafka · company.audit"]
```

- **История** в `company_versions` хранит версии компании и интервалы их действия.
- **Витрина** в `company_snapshot` хранит одну актуальную строку на ИНН. Из неё читают сервисы выдачи.
- **Outbox** в `company_outbox` хранит события об изменениях, которые Publisher должен доставить в Kafka.

## 2. Полный автоматический прогон

Нужны запущенный Docker Desktop, Docker Compose 2.20+, Python 3.11+, Go 1.24+ и файл модели курса `models/company-scoring-v1.dill`. Синтетический прогон использует `scripts/verify/fixture.env`. Ключи учебных СПАРК и АБС для него не нужны. [Инструкция проверки](VERIFY.md)

```powershell
cd C:\APIuniv\api-technologies-2026

docker version
docker compose version
python --version
go version
Test-Path .\models\company-scoring-v1.dill

python scripts/verify/run.py 99_run_all
```

`Test-Path` должен вывести `True`. `99_run_all` создаёт отдельный Compose-проект `apiuniv-verify` со своими томами, останавливается на первой ошибке и сохраняет логи в `reports/verify-*/`.

Можно запускать этапы отдельно. Выполняй их по порядку.

1. `python scripts/verify/run.py 00_preflight` проверяет версии, настройки, файл модели и свободные порты.
2. `python scripts/verify/run.py 10_up` поднимает чистый тестовый стек и ждёт окончания загрузки СПАРК, готовности витрины, ответа модели, доступности outbox и карточки через Gateway.
3. `python scripts/verify/run.py 20_lint_unit` запускает Ruff, юнит-тесты Python, `go vet` и `go test`.
4. `python scripts/verify/run.py 30_integration` применяет миграции и запускает тесты с живыми PostgreSQL и Redis. В предыдущем полном прогоне прошло **113 Python-тестов без пропусков**.
5. `python scripts/verify/run.py 40_e2e` проверяет REST, токен, группы, скоринг, SCD2, доставку события, отмену и коммит транзакции Kafka и старую БД без outbox.
6. `python scripts/verify/run.py 50_chaos` по очереди останавливает Redis, Kafka и PostgreSQL. После восстановления сверяет свежесть карточек и дочитывает события из Kafka.

Смотри `summary.txt` и лог конкретного этапа. В `40_e2e.log` ищи `company.changes прочитан` с реальным `event_id`, а в `50_chaos.log` — `Очередь догнала Kafka`. [Пример результатов](../reports/final.md)

## 3. Как пройти ту же цепочку руками

Начни с чистого **тестового** стека. `10_up` пересоздаёт тома `apiuniv-verify`, поэтому после перезапуска на нём снова будут исходные фикстуры. Если команда завершилась ошибкой, сначала посмотри её вывод и логи.

### Шаг 1. Поднять стек и проверить загрузку

```powershell
python scripts/verify/run.py 10_up

$dc = @(
    'compose', '-p', 'apiuniv-verify',
    '--env-file', 'scripts/verify/fixture.env',
    '-f', 'docker-compose.yml',
    '-f', 'scripts/verify/compose.fixture.yml'
)
docker @dc ps -a

$gw = 'http://127.0.0.1:18000'
$loader = 'http://127.0.0.1:18003'
$enrichment = 'http://127.0.0.1:18001'
$fixture = 'http://127.0.0.1:18009'
$inn = '9960000001'
$otherInn = '9960000002'
$headers = @{ Authorization = 'Bearer verify-local-token' }

Invoke-RestMethod "$loader/status"
Invoke-RestMethod "$enrichment/status"
```

В Loader ожидаются `initial_done=True`, `companies=2`, `versions=2`, `groups=1`. В Enrichment — `ready=True`, `companies=2`, `bank_clients=1`, `redis_keys=2`. Для `kafka-topics` нормален статус `Exited (0)`. Этот контейнер создаёт два топика и завершается.

Если данные не готовы, посмотри `last_error` и логи.

```powershell
docker @dc logs --tail=80 loader enrichment ml-model event-publisher
```

### Шаг 2. Проверить карточку, группу и токен

```powershell
$cardUrl = "$gw/v1/companies/$inn"

curl.exe -sS -i -H 'Authorization: Bearer verify-local-token' $cardUrl

$group = Invoke-RestMethod "$cardUrl/group" -Headers $headers
$filtered = Invoke-RestMethod "$cardUrl/group?onlyBankClients=true" -Headers $headers
$group.totalMembers
$filtered.members | Select-Object inn, isBankClient

curl.exe -sS -i $cardUrl
curl.exe -sS -i -H 'Authorization: Bearer wrong-token' $cardUrl
curl.exe -sS -i -H 'Authorization: Bearer verify-local-token' "$gw/v1/companies/abc"
curl.exe -sS -i -H 'Authorization: Bearer verify-local-token' "$gw/v1/companies/0000000000"
```

- Карточка возвращает `200`, нужный ИНН, `legalAddress`, `dataAsOf` и `X-Cache: HIT` после прогрева.
- В полной группе два участника. После фильтра остаётся `9960000002` с `isBankClient=true`.
- Четыре отрицательные проверки дают `401`, `401`, `400`, `404`. У ошибок Gateway значение `traceId` в JSON должно совпасть с заголовком `X-Request-Id`.

### Шаг 3. Проверить скоринг и модель

У второй синтетической компании отсутствует ОКВЭД. Это позволяет сразу проверить случай, на котором раньше падал скоринг.

```powershell
$otherUrl = "$gw/v1/companies/$otherInn"

(Invoke-RestMethod $otherUrl -Headers $headers).mainActivity
Invoke-RestMethod "$otherUrl/scoring" -Headers $headers

docker @dc exec -T scoring python -c "import grpc, os, scoring_pb2 as p, scoring_pb2_grpc as g; print(g.CompanyScoringStub(grpc.insecure_channel(os.environ['ML_MODEL_ADDR'])).GetInfo(p.InfoRequest(), timeout=3))"
```

В карточке `mainActivity.code` и `mainActivity.name` будут `null`. Скоринг должен вернуть `200`, `probability` от `0` до `1` и версию модели. `GetInfo` подтверждает доступность модели по gRPC и возвращает список признаков. Сравнение вероятности через Gateway с прямым gRPC-вызовом на тех же признаках делает `40_e2e`.

### Шаг 4. Изменить отчёт СПАРК и увидеть новую версию

`/revision` — ручка **синтетического источника** на порту `18009`. Ревизия `1` выдаёт новый адрес, ревизия `2` — изменённый отчёт с более ранним `ActualDate`.

```powershell
function Invoke-FixtureSync([int]$revision) {
    $null = Invoke-RestMethod "$fixture/revision" -Method Post `
        -ContentType 'application/json' `
        -Body (@{ revision = $revision } | ConvertTo-Json -Compress)
    Invoke-RestMethod "$loader/sync" -Method Post
}

$sync = Invoke-FixtureSync 1
$sync | Select-Object changed, created, last_sync_at
```

Должно быть `created=1`. Дождись, пока Enrichment увидит маркер этой синхронизации, и снова запроси карточку.

```powershell
$deadline = (Get-Date).AddSeconds(30)
do {
    $status = Invoke-RestMethod "$enrichment/status"
    if ($status.ready -and $status.last_sync_at -eq $sync.last_sync_at) { break }
    Start-Sleep -Seconds 1
} while ((Get-Date) -lt $deadline)

if (-not ($status.ready -and $status.last_sync_at -eq $sync.last_sync_at)) {
    throw 'Enrichment не догнал синхронизацию за 30 секунд'
}

(Invoke-RestMethod $cardUrl -Headers $headers).legalAddress

$historyUrl = "$enrichment/v1/internal/companies/$inn/history"
(Invoke-RestMethod $historyUrl).versions |
    Select-Object validFrom, validTo, isCurrent, changedFields
```

Адрес станет `Changed address`. В истории будет **две версии**. `validTo` первой совпадёт с `validFrom` второй, а `isCurrent=true` будет только у второй. Затем проверь повтор и старую дату.

```powershell
(Invoke-FixtureSync 1).created
(Invoke-FixtureSync 2).created
(Invoke-RestMethod $historyUrl).versionsCount
```

Ожидается **`0`, `0`, `2`**. Повтор отчёта и запоздавший отчёт не создают новую версию.

### Шаг 5. Проследить событие от PostgreSQL до Kafka

```powershell
docker @dc exec -T postgres psql -U verify -d verify -c `
  "SELECT event_id, version_id, inn, occurred_at, published_at FROM company_outbox WHERE inn = '9960000001' ORDER BY version_id;"

docker @dc exec -T event-publisher /publisher -healthcheck

$event = docker @dc exec -T kafka /opt/kafka/bin/kafka-console-consumer.sh `
  --bootstrap-server kafka:9092 --topic company.changes --from-beginning `
  --max-messages 1 --timeout-ms 6000 | ConvertFrom-Json

$event
```

На чистом тестовом стенде после предыдущего шага должна быть **одна строка outbox**. Если `published_at` ещё пустой, повтори SQL через пару секунд. `event_id` и `version_id` в Kafka должны совпасть со строкой PostgreSQL. Так проверяется доставка события, даже если сам брокер и топик были готовы ещё до изменения компании.

### Шаг 6. Проверить `processor/main.go`

Processor читает **одно** событие за запуск. Он записывает копию в `company.audit` и фиксирует входную позицию consumer group одной Kafka-транзакцией. Сначала специально отменим транзакцию, затем обработаем тот же оффсет с коммитом.

```powershell
if (-not $event.event_id) { throw 'Сначала прочитай событие из company.changes' }

$env:KAFKA_BROKERS = 'localhost:39093'

function Find-AuditEvent {
    docker @dc exec -T kafka /opt/kafka/bin/kafka-console-consumer.sh `
      --bootstrap-server kafka:9092 --topic company.audit --from-beginning `
      --isolation-level read_committed --timeout-ms 5000 |
      Select-String -SimpleMatch $event.event_id
}

$env:KAFKA_DEMO_ABORT = '1'
try {
    go -C services/company-events run ./cmd/processor
} finally {
    Remove-Item Env:KAFKA_DEMO_ABORT
}
@(Find-AuditEvent).Count

go -C services/company-events run ./cmd/processor
@(Find-AuditEvent).Count
Remove-Item Env:KAFKA_BROKERS
```

После отмены должно быть **`0`**, после коммита — **`1`**. Сравни `offset` в строках `aborted transaction` и `committed input offset`. Должно быть одно и то же значение. Таймаут консольного consumer в конце чтения ожидаем. [Документация Kafka-демо](../services/company-events/README.md)

### Шаг 7. Проверить отказы и прибрать стенд

После ручной проверки выполни `40_e2e` и `50_chaos` по порядку. Если ручной прогон уже создал событие, `40_e2e` пересоздаст синтетический стенд для чистой истории.

```powershell
python scripts/verify/run.py 40_e2e
python scripts/verify/run.py 50_chaos
```

- **Redis остановлен.** Новая карточка читается из PostgreSQL с `MISS`. После возврата Redis прогрев повторяется на том же маркере и карточка снова даёт `HIT`.
- **Kafka остановлена.** Событие остаётся в outbox с пустым `published_at`. После возврата брокера очередь опустошается и сообщение читается из топика.
- **PostgreSQL остановлен.** История отдаёт `503`, healthcheck Publisher сообщает о проблеме. После запуска базы история и доставленные события сохраняются.

Когда закончишь, `python scripts/verify/run.py teardown` удалит контейнеры, сеть и тома **тестового проекта `apiuniv-verify`**. Логи прогона останутся.

## 4. Проверка с учебными СПАРК и АБС

У основного стека свои порты. Gateway — `8000`, Enrichment — `8001`, Scoring — `8002`, Loader — `8003`, Client Info — `8004`, Group Companies — `8005`, Kafka — `29092`.

### Настройки и запуск

1. Проверь в локальном `.env`, что заполнены `SPARK_LOGIN`, `SPARK_PASSWORD`, `TEAM_API_KEY` и `GATEWAY_TOKEN`. Для модели нужен локальный файл или настроенный `MODEL_URL`. `.env.example` показывает названия и формат переменных.
2. Если PostgreSQL уже запускался на существующем томе, выполни шаг применения `002` и `003` из runbook. Автоматическая инициализация SQL срабатывает на новом томе. [Миграции существующего тома](LOCAL-RUNBOOK.md#2-поднять-контейнеры)
3. Подними стек и проверь состояние.

```powershell
docker compose config --quiet
docker compose up -d --build
docker compose ps -a

Invoke-RestMethod 'http://127.0.0.1:8003/status'
Invoke-RestMethod 'http://127.0.0.1:8001/status'
```

### Приёмка и мониторинг

После `initial_done=true` и `ready=true` запусти `check_project.py`. Возьми ИНН из своей витрины. На проверенном учебном наборе был `0201141964`.

```powershell
python scripts/check_project.py --inn 0201141964 --sync
```

Скрипт прочитает токен из `GATEWAY_TOKEN` или `.env`, вызовет инкремент, дождётся витрины и проверит API, PostgreSQL, Redis, Kafka, Publisher и gRPC. На контрольном наборе ожидались **1000 компаний, 73 группы, 451 клиент банка**. `created=0` в учебном окне допустим, если за этот период ничего не изменилось. Для строгого `demo.sh --acceptance` нужно выбрать окно с изменениями и взять эталон за **то же** окно. [Строгая приёмка](../README.md#проверка-перед-сдачей)

Для мониторинга подними дополнение и повтори чек с флагом.

```powershell
docker compose -f docker-compose.yml -f compose.monitoring.yml up -d prometheus grafana
curl.exe -fsS http://127.0.0.1:8003/metrics
python scripts/check_project.py --inn 0201141964 --monitoring
```

В Prometheus на `http://localhost:9090/targets` цель Loader должна быть `up`. В Grafana на `http://localhost:3000` видны длительность загрузки, ошибки и повторы SOAP.

## 5. За что отвечает каждый файл

Одинаковые служебные файлы сгруппированы. В каждом Python-сервисе `Dockerfile` собирает образ, `requirements.txt` описывает зависимости, `app/__init__.py` обозначает пакет, а `app/config.py`, где он есть, читает настройки из окружения.

### Корень репозитория

- `README.md` — быстрый запуск, архитектура, контракты и приёмка.
- `docker-compose.yml` — сеть, образы, внутренние зависимости, порты, тома и healthcheck основного стека.
- `compose.kafka.yml` — брокер Kafka в режиме KRaft, отдельный адрес для хоста и контейнера, создание `company.changes` и `company.audit`.
- `compose.monitoring.yml` — Prometheus и Grafana с их томами и конфигурацией.
- `.env` — локальная конфигурация с доступами и адресами. `.env.example` — шаблон с параметрами.
- `.dockerignore` — исключает из контекста сборки Git, локальные настройки, модель, отчёты и другие лишние файлы. Модель подключается к контейнеру отдельным томом.
- `.gitignore` — исключает локальные настройки, Python-кэши, модель и логи из Git. `.gitattributes` задаёт Git LFS для бинарных материалов и LF для Bash, SQL, Protobuf и файлов сборки.
- `Makefile` — сокращения для запуска, логов, тестов и генерации gRPC. `make reset` удаляет тома выбранного Compose-проекта.
- `.github/workflows/ci.yml` — CI поднимает тестовые PostgreSQL и Redis, применяет миграции, запускает проверки Python и Go, валидирует Compose и собирает образы.
- `api-design.md` — проектирование из ДЗ 2. `architecture/context.mmd` и `architecture/container.mmd` — исходники диаграмм, одноимённые `.png` — изображения для README. `.gitkeep` в `architecture/` и `models/` сохраняют каталоги в Git.

### `db/` — что хранится

- `migrations/001_init.sql` создаёт `company_versions`, `company_groups`, `load_state`, `bank_clients` и `company_snapshot`, а также индексы. У компании может быть только одна текущая версия.
- `migrations/002_company_outbox.sql` создаёт таблицу для событий, уникальность `version_id` и индекс по недоставленным записям.
- `migrations/003_scd2_interval.sql` выравнивает существующие обратные интервалы до нулевой длины и ставит `CHECK` на границы.
- `dev/seed_snapshot.sql` заполняет витрину несколькими вымышленными компаниями для проверки читающих сервисов напрямую. Для проверки всей загрузки через SOAP используется `scripts/verify/fixture.py`.

### `services/loader/` — загрузка СПАРК и история

- `app/main.py` поднимает FastAPI и фоновый поток. Здесь `/health`, `/status`, `/metrics` и `POST /sync`.
- `app/soap_client.py` выполняет SOAP-вызовы, авторизацию, пагинацию, повтор при временных ошибках и перелогин при истечении сессии.
- `app/spark_parse.py` превращает SOAP-ответ в поля компании и группы, разбирает даты и проверяет обязательные поля.
- `app/spark_errors.py` описывает типы ошибок. Например, `SkipCompany` означает пропуск одной записи, а `AuthFailed` — проблему с доступом.
- `app/rate_limiter.py` ограничивает частоту запросов из всех потоков Loader.
- `app/loader.py` выполняет первичную загрузку и обрабатывает пачки ИНН. После прерывания пропускает уже записанные компании.
- `app/incremental.py` загружает изменения после `last_sync_at`. Курсор продвигается после успешной обработки.
- `app/store.py` выбирает PostgreSQL или `LOADER_DRY_RUN` в памяти. В режиме PostgreSQL сохраняет группу и компанию в одной транзакции.
- `app/db.py` читает и записывает `load_state`, счётчики и список изменившихся ИНН.
- `app/scd2.py` сравнивает хэш атрибутов, обновляет историю и создаёт запись outbox при изменении существующей компании.
- `app/metrics.py` собирает счётчики, продолжительность загрузки, число повторов SOAP и время последнего успеха.
- `README.md` описывает Loader, его настройки, запуск и мониторинг.
- `tests/_stubs.py` подготавливает тестовые настройки и резервные заглушки. `test_loader.py` проверяет загрузку и инкремент, `test_soap_client.py` — пагинацию, сессии и повторы, `test_spark_parse.py` и `test_spark_parse_more.py` — разбор ответов. `test_db.py` проверяет транзакции в PostgreSQL, `test_scd2.py` — версии и интервалы, `test_metrics.py` — метрики.

### `services/enrichment/` — АБС, витрина и кэш

- `app/main.py` поднимает фоновый цикл, регистрирует ручки и общую обработку ошибок.
- `app/pipeline.py` ждёт первичную загрузку и отслеживает `last_sync_at`. Проверяет ИНН в АБС, пересобирает витрину и прогревает карточки. При сбое сохраняет причину и повторяет попытку.
- `app/abs_client.py` отправляет ИНН пачками до 500, разбирает флаги АБС и повторяет запросы при временных сбоях.
- `app/snapshot.py` собирает `company_snapshot` из текущих версий, справочника групп и флагов банка.
- `app/cache.py` записывает карточки в Redis с TTL и версией витрины, считает ключи.
- `app/status.py` отдаёт `/status` со счётчиками, маркером и готовностью. `app/history.py` отдаёт версии по ИНН и список изменившихся полей.
- `app/store.py` открывает соединение с PostgreSQL и преобразует строки запроса в словари. `app/wait.py` содержит отдельную функцию ожидания Loader, основной цикл делает эту проверку в `pipeline.py`.
- `tests/test_enrichment.py` проверяет АБС, сборку витрины, Redis, готовность и ручку истории.

### Gateway, Client Info и Group Companies

- `services/gateway/app/main.py` проверяет Bearer-токен, валидирует параметры и пересылает запрос нужному сервису. `app/config.py` задаёт адреса сервисов и таймаут.
- `services/client-info/app/main.py` отдаёт карточку и заголовок `X-Cache`. `app/repository.py` читает Redis, сверяет версию карточки с PostgreSQL и при промахе берёт строку из витрины. `tests/test_gateway_contract.py` проверяет маршрут через Gateway, кэш, резервное чтение и трассировку.
- `services/group-companies/app/main.py` принимает ИНН и `onlyBankClients`. `app/repository.py` читает группу и её участников из PostgreSQL. `tests/test_gateway_contract.py` проверяет состав группы, фильтр, ошибки и случай без группы.
- `README-handoff.md` в Client Info и Group Companies — заметки для команды о подключении, сценариях и контрактах этих сервисов.

### Scoring и ML Model

- `services/scoring/app/main.py` обрабатывает REST-запрос скоринга, выбирает дату расчёта и собирает ответ.
- `services/scoring/app/repository.py` читает компанию и участников группы из одной согласованной версии витрины.
- `services/scoring/app/features.py` считает возраст в полных месяцах, размер группы и число других клиентов банка. Для пустого ОКВЭД передаёт `UNKNOWN`. `tests/test_features.py` проверяет эти правила.
- `services/scoring/app/ml_client.py` вызывает gRPC `Predict` с таймаутом и преобразует ошибки gRPC в REST-ошибки.
- `services/ml-model/app/model_store.py` ищет локальный `.dill` или скачивает его, при заданном SHA-256 сверяет контрольную сумму.
- `services/ml-model/app/server.py` открывает артефакт модели, берёт порядок признаков из `meta.features` и обслуживает `GetInfo` и `Predict`.
- `proto/scoring.proto` задаёт gRPC-методы и формат сообщений. Из него генерируются Python-модули `scoring_pb2` и `scoring_pb2_grpc`.

### `services/company-events/` — Publisher и Processor

- `cmd/publisher/main.go` берёт недоставленную запись PostgreSQL, публикует JSON в `company.changes` с ключом ИНН и после подтверждения Kafka ставит `published_at`. `-once` обрабатывает максимум одну запись, `-healthcheck` проверяет БД, outbox, возраст очереди и Kafka. Если Kafka подтвердила запись, а PostgreSQL не сохранил отметку, возможна повторная доставка с тем же `event_id`.
- `cmd/processor/main.go` читает одно событие, пишет его в `company.audit` и фиксирует оффсет в той же транзакции Kafka. `KAFKA_DEMO_ABORT=1` включает демонстрационную отмену.
- `cmd/publisher/main_test.go` проверяет порог возраста очереди, пустую очередь, отсутствующую таблицу и настройку таймаута.
- `internal/kafka/brokers.go` разбирает `KAFKA_BROKERS`. `go.mod` объявляет Go-модуль и зависимости, `go.sum` хранит их контрольные суммы.
- `Dockerfile` собирает образ Publisher. `README.md` содержит команды запуска и ручного демо Processor.

### Общий код, контракты и метрики

- `libs/common/platform_common/__init__.py` обозначает пакет общего кода.
- `libs/common/platform_common/errors.py` задаёт общий формат `code`, `message`, `traceId`, обрабатывает ошибки валидации и добавляет `X-Request-Id`.
- `libs/common/platform_common/upstream.py` отправляет HTTP-запросы из Gateway, передаёт request ID и переводит таймауты и ошибки соединения в ответы API.
- `libs/common/platform_common/mapping.py` преобразует строки PostgreSQL в JSON карточки и группы, форматирует даты и версию кэша. `libs/common/tests/test_mapping.py` проверяет эти преобразования.
- `contracts/api-gateway/openapi.yaml` — внешний REST-контракт. `contracts/client-info-service/openapi.yaml`, `contracts/group-companies-service/openapi.yaml` и `contracts/scoring-service/openapi.yaml` — контракты трёх внутренних REST-сервисов. `contracts/ml-model/openapi.yaml` — исторический REST-контракт модели, текущий вызов описан в `.proto`.
- `monitoring/prometheus.yml` настраивает опрос Loader. `monitoring/grafana/provisioning/datasources/prometheus.yml` подключает источник метрик. `monitoring/grafana/provisioning/dashboards/loader.yml` указывает Grafana, откуда загрузить панели. `monitoring/grafana/dashboards/loader.json` содержит панели и запросы.

### Скрипты и документация

- `scripts/dev.py` создаёт `.env.local` с адресами для запуска на хосте, генерирует gRPC-модули в `.gen/`, запускает отдельные сервисы и Python-тесты.
- `scripts/smoke.sh` быстро проверяет `/health` сервисов и статус Loader.
- `scripts/check_project.py` проверяет готовность, REST, outbox, Kafka и gRPC. `--sync` добавляет инкремент, `--monitoring` проверяет Prometheus и Grafana.
- `scripts/demo.sh` проходит загрузку, синхронизацию, историю, карточку, группу и три прогноза. Пишет `demo-result.json`. `--acceptance` добавляет сравнение с эталоном.
- `scripts/check_scoring.py` собирает признаки отдельно из PostgreSQL и сравнивает прогноз Gateway с прямым вызовом `.dill`.
- `scripts/spark_probe.py` помогает диагностировать SOAP и форму ответов СПАРК.
- `scripts/verify/run.py` реализует этапы проверки. Одноимённые `.sh` и `.ps1` для `00_preflight`, `10_up`, `20_lint_unit`, `30_integration`, `40_e2e`, `50_chaos`, `99_run_all` и `teardown` запускают соответствующий этап.
- `scripts/verify/fixture.env` задаёт отдельные порты и настройки тестового стека. `scripts/verify/compose.fixture.yml` подключает синтетический источник. `scripts/verify/fixture.py` имитирует СПАРК и АБС и позволяет управлять ревизиями.
- `docs/TechSpec.md` — требования ДЗ. `docs/CONTRACTS.md` — договорённости между сервисами. `docs/CHANGES-hw4.md` — изменения архитектуры и контрактов. `docs/WORKFLOW.md` — правила команды.
- `docs/README.sections.md` — соответствие требований реализации. `docs/LOCAL-RUNBOOK.md` — команды запуска и диагностики. `docs/VERIFY.md` — сценарий повторяемой проверки. `docs/audit/findings.md` — находки и шаги воспроизведения. `reports/final.md` — фактические результаты аудита.

Для защиты проекта удобно пройти один ИНН по цепочке **карточка до изменения → `/sync` → две версии SCD2 → новый адрес через Gateway → тот же `event_id` в PostgreSQL и Kafka → отмена и коммит Processor**. На каждом переходе можно показать команду и результат.
