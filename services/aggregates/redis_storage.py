import math
import os
from datetime import datetime, timedelta, timezone
import redis

redis_client = redis.Redis(
    host=os.getenv("REDIS_HOST", "redis"),
    port=int(os.getenv("REDIS_PORT", 6379)),
    db=int(os.getenv("REDIS_DB", 0)),
    decode_responses=True
)

AGGREGATES_STREAM = "aggregates:updates"
AGGREGATES_GROUP = "aggregates-workers"
AGGREGATES_CONSUMER = "aggregates-worker-1"
AGGREGATES_READY_KEY = "aggregates:ready"
ACCOUNT_IDS_KEY = "aggregates:accounts"

def to_utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def timestamp_score(value):
    return int(to_utc(value).timestamp() * 1_000_000)


def add_transactions_to_history(account_id, transactions):
    account_id = str(account_id)

    history_key = f"account:{account_id}:transactions"
    amounts_key = f"account:{account_id}:transaction_amounts"

    with redis_client.pipeline(transaction=True) as pipe:
        for tx in transactions:
            transaction_id = str(tx["transaction_id"])

            pipe.zadd(
                history_key,
                {
                    transaction_id: timestamp_score(tx["timestamp"])
                },
                nx=True
            )

            pipe.hsetnx(
                amounts_key,
                transaction_id,
                str(float(tx["amount"]))
            )

        pipe.sadd(ACCOUNT_IDS_KEY, account_id)
        pipe.execute()


def prune_account_history(account_id, cutoff_time):
    history_key = f"account:{account_id}:transactions"
    amounts_key = f"account:{account_id}:transaction_amounts"

    cutoff = timestamp_score(cutoff_time)

    expired_ids = redis_client.zrangebyscore(
        history_key,
        "-inf",
        f"({cutoff}"
    )

    if not expired_ids:
        return

    with redis_client.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(
            history_key,
            "-inf",
            f"({cutoff}"
        )
        pipe.hdel(amounts_key, *expired_ids)
        pipe.execute()


def get_account_transactions(account_id, start_time, end_time):
    history_key = f"account:{account_id}:transactions"
    amounts_key = f"account:{account_id}:transaction_amounts"

    entries = redis_client.zrangebyscore(
        history_key,
        timestamp_score(start_time),
        f"({timestamp_score(end_time)}",
        withscores=True
    )

    if not entries:
        return []

    transaction_ids = [
        transaction_id for transaction_id, _ in entries
    ]

    amounts = redis_client.hmget(
        amounts_key,
        transaction_ids
    )

    return [
        {
            "transaction_id": transaction_id,
            "account_id": str(account_id),
            "amount": float(amount),
            "timestamp": datetime.fromtimestamp(
                score / 1_000_000,
                tz=timezone.utc
            )
        }
        for (transaction_id, score), amount in zip(entries, amounts)
        if amount is not None
    ]


def get_account_ids():
    return {
        str(account_id)
        for account_id in redis_client.smembers(ACCOUNT_IDS_KEY)
    }


def delete_account_data(account_id):
    account_id = str(account_id)

    with redis_client.pipeline(transaction=True) as pipe:
        pipe.delete(
            f"account:{account_id}:aggregates",
            f"account:{account_id}:transactions",
            f"account:{account_id}:transaction_amounts"
        )

        pipe.srem(ACCOUNT_IDS_KEY, account_id)
        pipe.execute()


def save_aggregates(account_id, aggregates, latest_transaction_time):
    account_id = str(account_id)

    expiration = math.ceil(
        (
            to_utc(latest_transaction_time)
            + timedelta(days=30)
        ).timestamp()
    )

    aggregate_key = f"account:{account_id}:aggregates"
    history_key = f"account:{account_id}:transactions"
    amounts_key = f"account:{account_id}:transaction_amounts"

    with redis_client.pipeline(transaction=True) as pipe:
        pipe.hset(
            aggregate_key,
            mapping={
                "avg_amount_30d": aggregates["avg_amount_30d"],
                "tx_count_24h": aggregates["tx_count_24h"]
            }
        )

        pipe.expireat(aggregate_key, expiration)
        pipe.expireat(history_key, expiration)
        pipe.expireat(amounts_key, expiration)

        pipe.execute()
