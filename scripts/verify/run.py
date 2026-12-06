"""Repeatable HW4 verification in its own Compose project and volumes."""
import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[2]
VERIFY = Path(__file__).resolve().parent
PROJECT = "apiuniv-verify"
REPORTS = ROOT / "reports"
FIRST, SECOND = "9960000001", "9960000002"
ENV_FILE = VERIFY / "fixture.env"
CONFIG = dict(line.split("=", 1) for line in ENV_FILE.read_text(encoding="utf-8").splitlines()
              if line and not line.startswith("#"))
PORTS = {service: int(CONFIG[key]) for service, key in {
    "gateway": "GATEWAY_HOST_PORT", "enrichment": "ENRICHMENT_HOST_PORT", "scoring": "SCORING_HOST_PORT",
    "loader": "LOADER_HOST_PORT", "client-info": "CLIENT_INFO_HOST_PORT", "group-companies": "GROUP_COMPANIES_HOST_PORT",
    "ml-model": "MODEL_HOST_PORT", "postgres": "POSTGRES_PORT", "redis": "REDIS_PORT",
    "kafka": "KAFKA_HOST_PORT", "fixture": "VERIFY_FIXTURE_PORT",
}.items()}
DOCKER_ENV = {key: value for key, value in os.environ.items()
              if not key.upper().startswith("COMPOSE_") and key.upper() not in CONFIG}
DOCKER_ENV.update(CONFIG)
DOCKER = ["docker", "compose", "-p", PROJECT, "--env-file", str(ENV_FILE),
          "-f", "docker-compose.yml", "-f", str(VERIFY / "compose.fixture.yml")]
HTTP = build_opener(ProxyHandler({}))
TOKEN = CONFIG["GATEWAY_TOKEN"]
TEST_DEPS = ("pytest", "ruff", "zeep", "psycopg", "redis", "httpx", "prometheus_client")
TEST_REQUIREMENTS = ("loader", "enrichment", "gateway", "client-info", "group-companies")


def ensure(condition, message):
    if not condition:
        raise RuntimeError(message)


def command(*args, env=None, capture=False, check=True, timeout=120, data=None):
    if not capture:
        print("+", subprocess.list2cmdline([str(arg) for arg in args]), flush=True)
    result = subprocess.run(args, cwd=ROOT, env=env, input=data, capture_output=capture,
                            text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if check and result.returncode:
        if capture:
            print(result.stdout.strip(), result.stderr.strip(), flush=True)
        raise RuntimeError(f"{args[0]} завершился с кодом {result.returncode}")
    return result


def compose(*args, **kwargs):
    return command(*DOCKER, *args, env=DOCKER_ENV, **kwargs)


def execute(service, *args, **kwargs):
    return compose("exec", "-T", service, *args, **kwargs)


def sql(query, db="verify"):
    return execute("postgres", "psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-U", "verify",
                   "-d", db, "-c", query, capture=True).stdout.strip()


def http(service, path, *, token=None, data=None, method=None, status=200):
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    if isinstance(data, dict):
        headers["Content-Type"] = "application/json"
        data = json.dumps(data).encode()
    request = Request(f"http://127.0.0.1:{PORTS[service]}{path}", data=data,
                      headers=headers, method=method)
    try:
        response = HTTP.open(request, timeout=8)
    except HTTPError as exc:
        response = exc
    with response:
        body = json.load(response)
        ensure(response.status == status, f"{service}{path}: HTTP {response.status}, ожидался {status}. {body}")
        return body, response.headers


def wait(description, predicate, timeout=45):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = predicate()
            if last:
                print(f"PASS {description}", flush=True)
                return last
        except (OSError, URLError, RuntimeError) as exc:
            last = str(exc)
        time.sleep(0.5)
    raise RuntimeError(f"{description}: не выполнено за {timeout} с. Последний результат: {last}")


def test_python():
    if all(importlib.util.find_spec(dep) for dep in TEST_DEPS):
        return sys.executable
    home = REPORTS / ".venv"
    python = home / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        command(sys.executable, "-m", "venv", str(home))
    args = [arg for service in TEST_REQUIREMENTS for arg in ("-r", f"services/{service}/requirements.txt")]
    command(str(python), "-m", "pip", "install", *args, "pytest", "ruff==0.15.12", timeout=300)
    return str(python)


def preflight():
    ensure(sys.version_info >= (3, 11), "Требуется Python 3.11+")
    command("docker", "version", "--format", "{{.Server.Version}}")
    version = compose("version", "--short", capture=True).stdout.strip().removeprefix("v")
    major, minor = (int(part) for part in version.split(".")[:2])
    ensure((major, minor) >= (2, 20), f"Требуется Docker Compose 2.20+, установлен {version}")
    go_version = command("go", "env", "GOVERSION", capture=True).stdout.strip().removeprefix("go")
    ensure(tuple(map(int, go_version.split(".")[:2])) >= (1, 24), f"Требуется Go 1.24+, установлен {go_version}")
    ensure((ROOT / "models/company-scoring-v1.dill").is_file(), "Положи модель курса в models/company-scoring-v1.dill")
    ensure({"DATABASE_URL", "REDIS_URL", "GATEWAY_TOKEN", "SPARK_URL", "ABS_URL"} <= CONFIG.keys(),
           "Некорректный scripts/verify/fixture.env")
    config = json.loads(compose("config", "--format", "json", capture=True).stdout)
    ensure(config["name"] == PROJECT, "Неверное имя проекта Compose")
    owned_ports = set()
    for line in compose("ps", "--format", "json", capture=True).stdout.splitlines():
        obj = json.loads(line)
        for record in obj if isinstance(obj, list) else [obj]:
            owned_ports.update(p["PublishedPort"] for p in (record.get("Publishers") or []))
    for service, port in PORTS.items():
        bindings = config["services"][service]["ports"]
        ensure(all(binding.get("host_ip") == "127.0.0.1" for binding in bindings),
               f"Тестовый {service} должен слушать только loopback")
        if port not in owned_ports:
            with socket.socket() as sock:
                try:
                    sock.bind(("127.0.0.1", port))
                except OSError as exc:
                    raise RuntimeError(f"Порт {port} для {service} занят другим процессом") from exc
    print(f"Compose {version}; Go {go_version}; тестовые порты и настройки проверены", flush=True)


def model_info():
    response = execute("ml-model", "python", "-c",
                       "import grpc,scoring_pb2 as p,scoring_pb2_grpc as g;"
                       "m=g.CompanyScoringStub(grpc.insecure_channel('localhost:50051'));"
                       "print(m.GetInfo(p.InfoRequest(),timeout=3).model_version)", capture=True)
    return response.stdout.strip()


def ready():
    wait("Loader закончил загрузку двух компаний", lambda: (
        (body := http("loader", "/status")[0])["initial_done"]
        and body["companies"] == 2 and not body["last_error"]), timeout=120)
    wait("Витрина и Redis готовы", lambda: (
        (body := http("enrichment", "/status")[0])["ready"]
        and body["companies"] == 2 and body["bank_clients"] == 1 and body["redis_keys"] == 2), timeout=120)
    wait("ML Model gRPC GetInfo", model_info)
    wait("Publisher: PostgreSQL, outbox, Kafka", lambda: (
        execute("event-publisher", "/publisher", "-healthcheck", capture=True, check=False).returncode == 0))
    wait("Gateway отдаёт карточку через Client Info", lambda: (
        http("gateway", f"/v1/companies/{FIRST}", token=TOKEN)[0]["inn"] == FIRST))


def teardown():
    compose("down", "--volumes", "--remove-orphans", timeout=120)


def up():
    teardown()
    compose("up", "-d", "--build", "--wait", "--wait-timeout", "120", timeout=480)
    ready()


def app_test_env(db="integration"):
    return {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "DATABASE_URL": f"postgresql://verify:verify@127.0.0.1:{PORTS['postgres']}/{db}",
            "REDIS_URL": f"redis://127.0.0.1:{PORTS['redis']}/1",
            "ABS_URL": f"http://127.0.0.1:{PORTS['fixture']}/abs", "TEAM_API_KEY": "verify"}


def lint_unit():
    python = test_python()
    command(python, "-m", "ruff", "check", "--no-cache", "--select", "E9,F63,F7,F82", "libs", "services", "scripts")
    command("go", "-C", "services/company-events", "vet", "./...")
    command("go", "-C", "services/company-events", "test", "./...")
    env = app_test_env()
    cases = [("libs/common", "test*.py"), ("services/scoring", "test*.py"),
             ("services/client-info", "test*.py"), ("services/group-companies", "test*.py")]
    cases += [("services/loader", pattern) for pattern in
              ("test_loader.py", "test_metrics.py", "test_soap_client.py", "test_spark_parse*.py")]
    for directory, pattern in cases:
        env["PYTHONPATH"] = os.pathsep.join((str(ROOT / directory), str(ROOT / "libs/common")))
        command(python, "-m", "unittest", "discover", "-s", f"{directory}/tests", "-p", pattern, env=env)


def integration():
    if sql("SELECT 1 FROM pg_database WHERE datname = 'integration'") != "1":
        execute("postgres", "createdb", "-U", "verify", "integration")
    for path in sorted((ROOT / "db/migrations").glob("*.sql")):
        execute("postgres", "psql", "-v", "ON_ERROR_STOP=1", "-U", "verify", "-d", "integration",
                "-f", f"/docker-entrypoint-initdb.d/{path.name}")
    python = test_python()
    env = app_test_env()
    env.update(TEST_DATABASE_URL=env["DATABASE_URL"], LOADER_TEST_DATABASE_URL=env["DATABASE_URL"], CI="true")
    command(python, "scripts/dev.py", "test", env=env)
    env["PYTHONPATH"] = os.pathsep.join((str(ROOT / "services/enrichment"), str(ROOT / "libs/common")))
    command(python, "-m", "pytest", "-p", "no:cacheprovider", "-q", "-rs", "services/enrichment/tests", env=env)


def card(inn=FIRST):
    return http("gateway", f"/v1/companies/{inn}", token=TOKEN)


def change(number):
    http("fixture", "/revision", data={"revision": number})
    return http("loader", "/sync", method="POST")[0]


def wait_marker(sync):
    wait("Витрина догнала " + sync["last_sync_at"], lambda: (
        (body := http("enrichment", "/status")[0])["ready"] and body["last_sync_at"] == sync["last_sync_at"]))


def kafka_values(topic, minimum=1):
    result = execute("kafka", "/opt/kafka/bin/kafka-console-consumer.sh", "--bootstrap-server", "kafka:9092",
                     "--topic", topic, "--from-beginning", "--isolation-level", "read_committed",
                     "--max-messages", str(minimum), "--timeout-ms", "4000", capture=True, check=False, timeout=12)
    return [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]


def delivered_event(event_count):
    event = wait("Outbox доставлен в Kafka", lambda: sql(
        "SELECT event_id::text FROM company_outbox WHERE inn = '9960000001' AND published_at IS NOT NULL "
        "ORDER BY version_id DESC LIMIT 1"))
    values = kafka_values("company.changes", event_count)
    ensure(any(record.get("event_id") == event and record.get("inn") == FIRST for record in values),
           f"В company.changes нет ожидаемого event_id {event}")
    print(f"PASS company.changes прочитан, event_id={event}", flush=True)
    return event


def verify_old_volume():
    execute("postgres", "dropdb", "-U", "verify", "--if-exists", "verify_old")
    execute("postgres", "createdb", "-U", "verify", "verify_old")
    try:
        def migrate(name):
            execute("postgres", "psql", "-v", "ON_ERROR_STOP=1", "-U", "verify", "-d", "verify_old",
                    "-f", f"/docker-entrypoint-initdb.d/{name}", capture=True)

        def probe():
            return compose("exec", "-T", "-e", "DATABASE_URL=postgresql://verify:verify@postgres:5432/verify_old",
                           "event-publisher", "/publisher", "-healthcheck", capture=True, check=False)
        migrate("001_init.sql")
        sql("INSERT INTO company_versions (inn, attrs_hash, valid_from, valid_to, is_current) "
            "VALUES ('9960000001', 'legacy', '2026-01-02T00:00:00Z', '2026-01-01T00:00:00Z', false)",
            db="verify_old")
        failed = probe()
        ensure(failed.returncode and "company_outbox" in failed.stderr, "Healthcheck пропустил отсутствие outbox")
        migrate("002_company_outbox.sql")
        migrate("003_scd2_interval.sql")
        ensure(sql("SELECT valid_from = valid_to FROM company_versions", db="verify_old") == "t",
               "Миграция 003 не исправила старую обратную границу")
        recovered = probe()
        ensure(recovered.returncode == 0, f"Publisher после миграции: {recovered.stderr}")
        sql("INSERT INTO company_outbox (version_id, inn, occurred_at) "
            "VALUES (1, '9960000001', now() - interval '1 minute')", db="verify_old")
        failed = probe()
        ensure(failed.returncode and "oldest pending" in failed.stderr, "Healthcheck пропустил старое событие")
        print("PASS старый том и возраст события", flush=True)
    finally:
        execute("postgres", "dropdb", "-U", "verify", "--if-exists", "verify_old")


def e2e():
    if sql("SELECT count(*) FROM company_outbox WHERE inn = '9960000001'") != "0":
        up()
    path = f"/v1/companies/{FIRST}"
    for token in (None, "invalid-fixture-token"):
        body, headers = http("gateway", path, token=token, status=401)
        ensure(body["code"] == "UNAUTHORIZED" and body["traceId"] == headers["X-Request-Id"], "Bearer или traceId")
    ensure(card()[1]["X-Cache"] == "HIT", "Карточка не прогрелась")
    group = http("gateway", path + "/group", token=TOKEN)[0]
    filtered = http("gateway", path + "/group?onlyBankClients=true", token=TOKEN)[0]
    ensure(group["totalMembers"] == 2 and [m["inn"] for m in filtered["members"]] == [SECOND], "Группа или фильтр")
    ensure(card(SECOND)[0]["mainActivity"] == {"code": None, "name": None}, "REST для отсутствующего ОКВЭД")
    score = http("gateway", f"/v1/companies/{SECOND}/scoring", token=TOKEN)[0]["probability"]
    ensure(0 <= score <= 1, "Некорректная вероятность")
    today = datetime.now(timezone.utc).date()
    age = (today.year - 2012) * 12 + today.month - 3 - (today.day < 15)
    score_direct = execute("ml-model", "python", "-c",
                           "import grpc,scoring_pb2 as p,scoring_pb2_grpc as g;"
                           "m=g.CompanyScoringStub(grpc.insecure_channel('localhost:50051'));"
                           f"print(m.Predict(p.PredictRequest(inn='{SECOND}',"
                           f"numeric={{'companyAgeMonths':{age},'groupSize':2,'groupBankClientsCount':0}},"
                           "categorical={'mainActivityCode':'UNKNOWN','status':'ACTIVE'}),timeout=3).score)",
                           capture=True).stdout.strip()
    ensure(math.isclose(score, float(score_direct), abs_tol=1e-12), "Прямой gRPC-скор отличается")
    print(f"PASS Gateway и прямой gRPC на одинаковых признаках, score={score}", flush=True)
    health = json.loads(compose("config", "--format", "json", capture=True).stdout)
    for service, route in (("client-info", path), ("group-companies", path + "/group"),
                           ("scoring", path + "/scoring")):
        ensure(all(binding.get("host_ip") == "127.0.0.1" for binding in health["services"][service]["ports"]),
               f"{service} опубликован вне loopback")
        for token in (None, "invalid-fixture-token"):
            ensure(http(service, route, token=token)[0]["inn"] == FIRST, f"Локальная диагностика {service}")

    sync = change(1)
    ensure(sync["created"] == 1, "Изменение не создало одну версию")
    wait_marker(sync)
    ensure(card()[0]["legalAddress"] == "Changed address", "Карточка не обновилась")
    ensure(change(1)["created"] == 0, "Повтор того же отчёта создал версию")
    ensure(change(2)["created"] == 0, "Старый ActualDate создал версию")
    history = http("enrichment", f"/v1/internal/companies/{FIRST}/history")[0]
    versions = history["versions"]
    ensure(len(versions) == 2 and versions[0]["validTo"] == versions[1]["validFrom"]
           and versions[1]["isCurrent"] and versions[1]["attrs"]["legal_address"] == "Changed address", "Интервалы SCD2")
    ensure(sql("SELECT count(*) FROM company_outbox WHERE inn = '9960000001'") == "1", "Дубликаты событий")
    event = delivered_event(1)
    env = {**os.environ, "KAFKA_BROKERS": f"localhost:{PORTS['kafka']}", "KAFKA_DEMO_ABORT": "1"}
    go = ("go", "-C", "services/company-events", "run", "./cmd/processor")
    command(*go, env=env)
    ensure(not kafka_values("company.audit"), "Отменённая транзакция видна read_committed")
    env.pop("KAFKA_DEMO_ABORT")
    command(*go, env=env)
    ensure(any(item["event_id"] == event for item in kafka_values("company.audit")), "Нет зафиксированного аудита")
    verify_old_volume()


def chaos():
    if sql("SELECT count(*) FROM company_outbox WHERE inn = '9960000001'") != "1":
        e2e()
    compose("stop", "redis")
    try:
        sync = change(3)
        ensure(sync["created"] == 1, "Loader потерял изменение при остановленном Redis")
        wait("Enrichment распознал сбой прогрева", lambda: (
            (body := http("enrichment", "/status")[0])["ready"] is False and body["last_error"]))
        body, headers = card()
        ensure(body["legalAddress"] == "Redis recovery" and headers["X-Cache"] == "MISS",
               "Client Info не прочитал свежие данные из PostgreSQL")
    finally:
        compose("start", "redis")
    ensure(card()[0]["legalAddress"] == "Redis recovery", "Redis вернул старую карточку после запуска")
    wait_marker(sync)
    ensure(card()[1]["X-Cache"] == "HIT", "Redis не прогрелся на том же маркере")
    delivered_event(2)

    compose("stop", "kafka")
    try:
        sync = change(4)
        ensure(sync["created"] == 1, "Loader не записал изменение при остановленной Kafka")
        wait("Запись осталась в outbox", lambda: sql(
            "SELECT count(*) FROM company_outbox WHERE inn = '9960000001' AND published_at IS NULL") == "1")
        env = {**DOCKER_ENV, "COMPOSE_PROJECT_NAME": PROJECT, "COMPOSE_PATH_SEPARATOR": os.pathsep,
               "COMPOSE_FILE": os.pathsep.join((str(ROOT / "docker-compose.yml"), str(VERIFY / "compose.fixture.yml"))),
               "COMPOSE_ENV_FILES": str(ENV_FILE)}
        check = command(sys.executable, "-X", "utf8", "-c",
                        "import sys; sys.path.insert(0,'scripts'); import check_project as c; "
                        "r=c.Report(3,10); c.wait_outbox(r,1); sys.exit(int(r.counts['FAIL'] > 0))",
                        env=env, capture=True, check=False)
        ensure(check.returncode == 1 and "не доставлено событий: 1" in check.stderr,
               f"check_project не обнаружил зависшую очередь: {check.stderr}")
        print("PASS check_project завершился с ошибкой при зависшей очереди", flush=True)
    finally:
        compose("start", "kafka")
    wait("Очередь догнала Kafka", lambda: sql("SELECT count(*) FROM company_outbox WHERE published_at IS NULL") == "0")
    delivered_event(3)

    compose("stop", "postgres")
    try:
        ensure(http("enrichment", f"/v1/internal/companies/{FIRST}/history", status=503)[0]["code"]
               == "SERVICE_UNAVAILABLE", "История не возвращает договорный код при сбое БД")
        ensure(execute("event-publisher", "/publisher", "-healthcheck", capture=True, check=False).returncode != 0,
               "Publisher пропустил сбой БД")
    finally:
        compose("start", "postgres")
    wait("События сохранились после перезапуска PostgreSQL", lambda: sql(
        "SELECT count(*) FROM company_outbox WHERE inn = '9960000001' AND published_at IS NOT NULL") == "3")
    wait("Карточка после перезапуска PostgreSQL", lambda: card()[0]["legalAddress"] == "Kafka recovery")
    ready()


STEPS = {"00_preflight": preflight, "10_up": up, "20_lint_unit": lint_unit, "30_integration": integration,
         "40_e2e": e2e, "50_chaos": chaos}


def run_all():
    REPORTS.mkdir(exist_ok=True)
    run = REPORTS / datetime.now().astimezone().strftime("verify-%Y%m%d-%H%M%S-%f")
    run.mkdir()
    results = []
    for step in STEPS:
        path = run / f"{step}.log"
        print(f"{step} — {path}", flush=True)
        with path.open("w", encoding="utf-8") as log:
            result = subprocess.run([sys.executable, "-X", "utf8", "-u", str(Path(__file__)), step],
                                    cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
        results.append((step, "PASS" if result.returncode == 0 else "FAIL"))
        if result.returncode:
            print("\n".join(path.read_text(encoding="utf-8").splitlines()[-25:]))
            break
    lines = ["Step             Result", "---------------- ------"] + [f"{step:16} {status}" for step, status in results]
    summary = "\n".join(lines) + "\n"
    (run / "summary.txt").write_text(summary, encoding="utf-8")
    print(summary, end="")
    return int(results[-1][1] == "FAIL")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=[*STEPS, "99_run_all", "teardown"])
    args = parser.parse_args()
    try:
        if args.step == "99_run_all":
            return run_all()
        if args.step == "teardown":
            teardown()
        else:
            STEPS[args.step]()
        return 0
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f"FAIL {args.step}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
