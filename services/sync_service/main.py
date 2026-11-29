import os
import time
import logging
import threading
import uvicorn
from fastapi import FastAPI
from datetime import datetime, timedelta, timezone

import requests
import psycopg
import redis

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("sync")

ABS_URL = os.getenv("ABS_URL", "https://api.external-services.dataprosvet.ru/abs")
DATA_URL = os.getenv("CLIENT_DATA_URL", "https://api.external-services.dataprosvet.ru/client-data")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://antifraud:antifraud@postgres:5432/antifraud")
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
TEAM_API_KEY = os.getenv("TEAM_API_KEY", "")

r = redis.Redis(host=REDIS_HOST, port=6379, decode_responses=True)

def request(method, url, **kwargs):
    headers = dict(kwargs.pop("headers", {}) or {})
    if TEAM_API_KEY:
        headers["X-API-Key"] = TEAM_API_KEY
    kwargs["headers"] = headers
    kwargs.setdefault("timeout", (5, 30))
    for attempt in range(5):
        try:
            response = requests.request(method, url, **kwargs)
            if response.status_code in (429, 503):
                delay = response.headers.get("Retry-After")
                time.sleep(float(delay) if delay and delay.isdigit() else 2 ** attempt)
                continue
            if response.status_code in (401, 404):
                log.warning("External API returned %s for %s", response.status_code, url)
                return None
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)

def pages(path, params=None, base=ABS_URL):
    cursor = None
    while True:
        query = dict(params or {})
        query["limit"] = 100
        if cursor:
            query["cursor"] = cursor
        data = request("GET", f"{base}{path}", params=query)
        if not data:
            break
        yield from data.get("items", [])
        cursor = data.get("nextCursor")
        if not cursor:
            break

def init_db():
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS clients (
            client_id TEXT PRIMARY KEY, data JSONB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS accounts (
            account_id TEXT PRIMARY KEY, client_id TEXT NOT NULL, data JSONB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS transactions (
            transaction_id TEXT PRIMARY KEY, account_id TEXT NOT NULL,
            client_id TEXT NOT NULL, amount DOUBLE PRECISION NOT NULL,
            currency TEXT NOT NULL, timestamp TIMESTAMPTZ NOT NULL,
            merchant_id TEXT, region_code TEXT NOT NULL, data JSONB NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tx_account_time
        ON transactions(account_id, timestamp);
        """)

def sync_clients():
    count = 0
    with psycopg.connect(DATABASE_URL) as conn:
        for client in pages("/v1/clients", {"type": "individual"}):
            conn.execute(
                """INSERT INTO clients(client_id,data) VALUES(%s,%s)
                ON CONFLICT(client_id) DO UPDATE SET data=EXCLUDED.data""",
                (client["client_id"], psycopg.types.json.Jsonb(client))
            )
            for account_id in client.get("accounts", []):
                account = request("GET", f"{ABS_URL}/v1/accounts/{account_id}")
                if account:
                    conn.execute(
                        """INSERT INTO accounts(account_id,client_id,data)
                        VALUES(%s,%s,%s) ON CONFLICT(account_id)
                        DO UPDATE SET client_id=EXCLUDED.client_id,data=EXCLUDED.data""",
                        (account["account_id"], account["client_id"],
                         psycopg.types.json.Jsonb(account))
                    )
            count += 1
    log.info("Clients synchronized: %s", count)

def sync_transactions():
    start = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    end = datetime.now(timezone.utc).isoformat()
    count = 0
    with psycopg.connect(DATABASE_URL) as conn:
        for tx in pages("/v1/transactions", {"from": start, "to": end}):
            conn.execute(
                """INSERT INTO transactions
                (transaction_id,account_id,client_id,amount,currency,timestamp,
                 merchant_id,region_code,data)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(transaction_id) DO NOTHING""",
                (tx["transaction_id"], tx["account_id"], tx["client_id"],
                 tx["amount"], tx["currency"], tx["timestamp"],
                 tx.get("merchant_id"), tx["region_code"],
                 psycopg.types.json.Jsonb(tx))
            )
            count += 1
    log.info("Transactions processed: %s", count)

def sync_persons_and_risks():
    with psycopg.connect(DATABASE_URL) as conn:
        ids = [row[0] for row in conn.execute("SELECT client_id FROM clients")]
    for i in range(0, len(ids), 100):
        batch = ids[i:i+100]
        data = request("POST", f"{DATA_URL}/v1/persons:batch",
                       json={"client_ids": batch})
        if data:
            for person in data.get("items", []):
                r.set(f"person:{person['client_id']}", str(person))
        time.sleep(0.05)

    regions = request("GET", f"{DATA_URL}/v1/regions")
    if regions:
        for item in regions:
            r.set(f"region_risk:{item['region_code']}", item["risk_score"])

    for merchant in pages("/v1/merchants/risk", base=DATA_URL):
        r.set(f"merchant_risk:{merchant['merchant_id']}", merchant["risk_score"])

def build_aggregates():
    with psycopg.connect(DATABASE_URL) as conn:
        rows = conn.execute("""
            SELECT account_id,
                   AVG(amount) AS avg_amount,
                   COUNT(*) AS count_30d,
                   COUNT(*) FILTER (
                       WHERE timestamp >= NOW() - INTERVAL '24 hours'
                   ) AS tx_count
            FROM transactions
            WHERE timestamp >= NOW() - INTERVAL '30 days'
            GROUP BY account_id
        """).fetchall()

    pipe = r.pipeline()

    for account_id, avg_amount, count_30d, tx_count in rows:
        pipe.hset(f"account:{account_id}", mapping={
            "avg_amount_30d": float(avg_amount),
            "count_30d": int(count_30d),
            "tx_count_24h": int(tx_count)
        })

    pipe.execute()
    log.info("Account aggregates built: %s", len(rows))

app = FastAPI(title="Sync Service", version="1.0.0")


@app.get("/health")
def health():
    try:
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute("SELECT 1")

        r.ping()

        return {
            "status": "healthy",
            "postgres": "connected",
            "redis": "connected"
        }
    except Exception:
        log.exception("Health check failed")
        return {
            "status": "unhealthy",
            "postgres": "unknown",
            "redis": "unknown"
        }


@app.get("/stats")
def stats():
    with psycopg.connect(DATABASE_URL) as conn:
        clients = conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
        accounts = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        transactions = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]

    aggregates = sum(1 for _ in r.scan_iter(match="account:*"))

    return {
        "clients": clients,
        "accounts": accounts,
        "transactions": transactions,
        "account_aggregates": aggregates
    }


def start_http_server():
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning")

def main():
    server_thread = threading.Thread(target=start_http_server, daemon=True)
    server_thread.start()

    while True:
        try:
            init_db()
            sync_clients()
            sync_transactions()
            sync_persons_and_risks()
            build_aggregates()
            log.info("Initial synchronization completed")
            break
        except Exception:
            log.exception("Synchronization failed; retrying in 15 seconds")
            time.sleep(15)

    while True:
        try:
            sync_transactions()
            build_aggregates()
        except Exception:
            log.exception("Periodic transaction refresh failed")
        time.sleep(300)

if __name__ == "__main__":
    main()
