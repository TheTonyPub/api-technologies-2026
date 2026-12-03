from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .db import load_transactions

from .redis_storage import (
    add_transactions_to_history,
    delete_account_data,
    get_account_ids,
    get_account_transactions,
    prune_account_history,
    save_aggregates
)


def to_datetime(value):
    """Приводит дату к UTC."""

    if isinstance(value, str):
        value = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def calculate_account_aggregates(transactions, as_of_time):
    """Рассчитывает два агрегата."""

    start_30d = as_of_time - timedelta(days=30)
    start_24h = as_of_time - timedelta(hours=24)

    history = [
        tx for tx in transactions
        if start_30d <= to_datetime(tx["timestamp"]) < as_of_time
    ]

    if not history:
        return None

    avg_amount_30d = (
        sum(float(tx["amount"]) for tx in history) / len(history)
    )

    tx_count_24h = sum(
        1 for tx in history
        if start_24h <= to_datetime(tx["timestamp"]) < as_of_time
    )

    return {
        "avg_amount_30d": avg_amount_30d,
        "tx_count_24h": tx_count_24h
    }


def _refresh_one_account(account_id, as_of_time):
    """Пересчитывает агрегаты одного счёта."""

    start_30d = as_of_time - timedelta(days=30)

    prune_account_history(account_id, start_30d)

    history = get_account_transactions(
        account_id,
        start_30d,
        as_of_time
    )

    aggregates = calculate_account_aggregates(
        history,
        as_of_time
    )

    if aggregates is None:
        delete_account_data(account_id)
        return

    latest_time = max(
        to_datetime(tx["timestamp"])
        for tx in history
    )

    save_aggregates(
        account_id,
        aggregates,
        latest_time
    )


def refresh_redis_from_database():
    """Загружает историю из PostgreSQL и пересчитывает агрегаты."""

    transactions = load_transactions()

    accounts = defaultdict(list)

    for tx in transactions:
        accounts[str(tx["account_id"])].append(tx)

    for account_id, account_transactions in accounts.items():
        add_transactions_to_history(
            account_id,
            account_transactions
        )

    as_of_time = datetime.now(timezone.utc)

    for account_id in get_account_ids():
        _refresh_one_account(account_id, as_of_time)

    return len(transactions)


def update_aggregates_for_transaction(transaction):
    """Обновляет агрегаты после операции из Gateway."""

    account_id = str(transaction["account_id"])
    operation_time = to_datetime(transaction["timestamp"])

    normalized = {
        "transaction_id": str(transaction["transaction_id"]),
        "account_id": account_id,
        "amount": float(transaction["amount"]),
        "timestamp": operation_time
    }

    add_transactions_to_history(
        account_id,
        [normalized]
    )

    as_of_time = max(
        datetime.now(timezone.utc),
        operation_time + timedelta(microseconds=1)
    )

    _refresh_one_account(account_id, as_of_time)
