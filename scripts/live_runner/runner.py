import requests
import time
import json
import os
import re
import subprocess
from datetime import datetime
import numpy as np

# настройки
BASE_URL = "https://api.external-services.dataprosvet.ru"
API_KEY = "5aed13ff8ca5bdc81dda880f27dc0879"
HEADERS = {"X-API-Key": API_KEY}

# локально стучимся на localhost, в докере - на gateway
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:8002")

DECISION_CONTAINER = "api-technologies-2026-decision-service-1"


def get_transactions(after=None):
    """Получаем пачку транзакций из мока АБС."""
    params = {}
    if after:
        params["after"] = after

    resp = requests.get(
        f"{BASE_URL}/abs/v1/transactions/live",
        headers=HEADERS,
        params=params,
        timeout=10
    )
    resp.raise_for_status()
    return resp.json()


def send_to_gateway(tx):
    """Отправляем транзакцию в наш Gateway и замеряем время."""
    payload = {
        "transaction_id": tx["transaction_id"],
        "user_id": tx["client_id"],
        "account_id": tx["account_id"],
        "amount": float(tx["amount"]),
        "currency": tx.get("currency", "RUB"),
        "timestamp": tx["timestamp"],
        "merchant_id": tx.get("merchant_id"),
        "region_code": tx.get("region_code"),
    }

    start = time.time()
    resp = requests.post(f"{GATEWAY_URL}/v1/events", json=payload, timeout=5)
    elapsed_ms = (time.time() - start) * 1000

    return resp, elapsed_ms


def parse_verdicts_from_logs():
    """Читаем логи контейнера decision-service и вытаскиваем вердикты.
    Формат строки: [Decision] tx=... score=... thr=... -> verdict=1
    """
    verdicts = {}

    try:
        result = subprocess.run(
            ["docker", "logs", "--tail", "20000", DECISION_CONTAINER],
            capture_output=True,
            text=True,
            check=True,
        )

        # регулярка под наш print из server.py
        pattern = re.compile(r"tx=(\S+)\s+score=[\d.]+\s+thr=[\d.]+\s+->\s+verdict=(\d+)")

        for line in result.stdout.splitlines():
            m = pattern.search(line)
            if m:
                tx_id = m.group(1)
                v = int(m.group(2))
                verdicts[tx_id] = v
    except Exception as e:
        print(f"Не удалось прочитать логи: {e}")

    return verdicts


def main():
    print("Start runner...")
    after = None
    processed = {}  # tx_id -> эталон (is_fraud)
    latencies = []

    start_all = time.time()

    # 1 час прогона
    LIMIT_SECONDS = 3600

    while time.time() - start_all < LIMIT_SECONDS:
        try:
            data = get_transactions(after)

            # мок отдает ключ items
            for tx in data.get("items", []):
                resp, ms = send_to_gateway(tx)

                if resp.status_code == 202:
                    tx_id = tx["transaction_id"]
                    
                    # берем эталон из поля is_fraud (0 или 1)
                    actual = int(tx.get("is_fraud", 0))
                    
                    processed[tx_id] = actual
                    latencies.append(ms)
                elif resp.status_code in (400, 422):
                    # валидация - просто скипаем
                    print(f"bad request for {tx['transaction_id']}: {resp.text[:100]}")

                after = tx["transaction_id"]

            # чтобы не спамить, спим чуть-чуть
            time.sleep(0.05)

        except Exception as e:
            print(f"error: {e}")
            time.sleep(5)

    print(f"Отправлено {len(processed)} транзакций. Ждем 5 минут...")
    time.sleep(300)

    print("Собираем вердикты из логов...")
    verdicts = parse_verdicts_from_logs()

    # считаем confusion matrix
    tp = fp = fn = tn = 0
    matched = 0

    for tx_id, actual in processed.items():
        if tx_id not in verdicts:
            continue

        matched += 1
        pred = verdicts[tx_id]

        if pred == 1 and actual == 1:
            tp += 1
        elif pred == 1 and actual == 0:
            fp += 1
        elif pred == 0 and actual == 1:
            fn += 1
        else:
            tn += 1

    # метрики
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0

    # p95 по времени ответа
    if latencies:
        p95 = float(np.percentile(latencies, 95))
    else:
        p95 = 0.0

    result = {
        "total_processed": len(processed),
        "matched": matched,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "p95_ms": round(p95, 2),
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "time": datetime.now().isoformat(),
    }

    with open("demo-result.json", "w") as f:
        json.dump(result, f, indent=2)

    print("Готово. Результат в demo-result.json")
    print(result)


if __name__ == "__main__":
    main()
