
import os
import logging
from datetime import datetime, timezone

import grpc
import redis
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from services.ml_service.proto import ml_service_pb2
from services.ml_service.proto import ml_service_pb2_grpc
from services.decision_service.proto import decision_pb2
from services.decision_service.proto import decision_pb2_grpc


logging.basicConfig(level=logging.INFO)
log = logging.getLogger("gateway")

REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))

ML_GRPC_HOST = os.getenv("ML_GRPC_HOST", "ml-grpc")
ML_GRPC_PORT = int(os.getenv("ML_GRPC_PORT", "50051"))

DECISION_GRPC_HOST = os.getenv("DECISION_GRPC_HOST", "decision-service")
DECISION_GRPC_PORT = int(os.getenv("DECISION_GRPC_PORT", "50052"))


r = redis.Redis(
    host=REDIS_HOST,
    port=REDIS_PORT,
    decode_responses=True,
)

app = FastAPI(
    title="Anti-Fraud Gateway",
    version="1.0.0",
)


class TransactionRequest(BaseModel):
    transaction_id: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    account_id: str = Field(min_length=1)
    amount: float = Field(gt=0)
    currency: int | None = None
    timestamp: datetime

    # Дополнительные сведения для обогащения признаков.
    # В базовом OpenAPI-контракте эти поля не обязательны.
    merchant_id: str | None = None
    region_code: str | None = None


class TransactionAcceptedResponse(BaseModel):
    transaction_id: str
    status: str
    accepted_at: datetime


class ErrorResponse(BaseModel):
    detail: str


@app.get("/health")
def health():
    try:
        r.ping()
        return {"status": "ok"}
    except redis.RedisError as exc:
        log.exception("Redis is unavailable")
        raise HTTPException(
            status_code=503,
            detail="Redis is unavailable",
        ) from exc


@app.post(
    "/v1/events",
    response_model=TransactionAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def process_transaction_event(tx: TransactionRequest):
    account_key = f"account:{tx.account_id}"

    try:
        account_data = r.hgetall(account_key)

        avg_amount_30d = float(
            account_data.get("avg_amount_30d", tx.amount)
        )
        tx_count_24h = int(
            account_data.get("tx_count_24h", 0)
        )

        geo_risk = 0.0
        if tx.region_code:
            value = r.get(f"region_risk:{tx.region_code}")
            if value is not None:
                geo_risk = float(value)

        merchant_risk = 0.0
        if tx.merchant_id:
            value = r.get(f"merchant_risk:{tx.merchant_id}")
            if value is not None:
                merchant_risk = float(value)

    except (redis.RedisError, ValueError) as exc:
        log.exception("Cannot get transaction features")
        raise HTTPException(
            status_code=503,
            detail="Cannot get transaction features",
        ) from exc

    timestamp = tx.timestamp
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)

    features = {
        "amount": tx.amount,
        "avg_amount_30d": avg_amount_30d,
        "tx_count_24h": tx_count_24h,
        "geo_risk": geo_risk,
        "merchant_risk": merchant_risk,
        "hour": timestamp.astimezone(timezone.utc).hour,
    }

    try:
        with grpc.insecure_channel(
            f"{ML_GRPC_HOST}:{ML_GRPC_PORT}"
        ) as channel:
            stub = ml_service_pb2_grpc.MLServiceStub(channel)

            ml_request = ml_service_pb2.InferenceRequest(
                transaction_id=tx.transaction_id,
                client_id=tx.user_id,
                features=ml_service_pb2.InferenceFeatures(
                    amount=features["amount"],
                    avg_amount_30d=features["avg_amount_30d"],
                    tx_count_24h=features["tx_count_24h"],
                    geo_risk=features["geo_risk"],
                    merchant_risk=features["merchant_risk"],
                    hour=features["hour"],
                ),
            )

            ml_result = stub.CheckTransaction(
                ml_request,
                timeout=2.0,
            )

    except grpc.RpcError as exc:
        log.exception("ML Service is unavailable")
        raise HTTPException(
            status_code=503,
            detail="ML Service is unavailable",
        ) from exc

    try:
        with grpc.insecure_channel(
            f"{DECISION_GRPC_HOST}:{DECISION_GRPC_PORT}"
        ) as channel:
            stub = decision_pb2_grpc.DecisionServiceStub(channel)

            decision_request = decision_pb2.DecisionRequest(
                transaction_id=tx.transaction_id,
                score=ml_result.score,
                threshold=ml_result.threshold,
            )

            stub.MakeDecision(
                decision_request,
                timeout=2.0,
            )

    except grpc.RpcError as exc:
        log.exception("Decision Service is unavailable")
        raise HTTPException(
            status_code=503,
            detail="Decision Service is unavailable",
        ) from exc

    # Атомарная проверка идемпотентности и обновление агрегатов.
    try:
        marker = f"gateway:processed:{tx.transaction_id}"

        lua_script = """
        local marker = KEYS[1]
        local account_key = KEYS[2]

        local amount = tonumber(ARGV[1])
        local ttl = tonumber(ARGV[2])

        local old_avg = tonumber(redis.call(
            'HGET', account_key, 'avg_amount_30d'
        )) or amount

        local old_count = tonumber(redis.call(
            'HGET', account_key, 'count_30d'
        )) or 0

        local old_tx_count = tonumber(redis.call(
            'HGET', account_key, 'tx_count_24h'
        )) or 0

        if not amount or not ttl or old_count < 0 then
            return redis.error_reply('Invalid aggregate values')
        end

        local is_new = redis.call(
            'SET', marker, '1', 'EX', ttl, 'NX'
        )

        if not is_new then
            return 0
        end

        local new_count = old_count + 1
        local new_average = (
            old_avg * old_count + amount
        ) / new_count

        redis.call(
            'HSET', account_key,
            'avg_amount_30d', new_average,
            'count_30d', new_count,
            'tx_count_24h', old_tx_count + 1
        )

        return 1
        """

        r.eval(
            lua_script,
            2,
            marker,
            account_key,
            tx.amount,
            60 * 60 * 24 * 31,
        )

    except (redis.RedisError, ValueError) as exc:
        log.exception("Cannot update Redis aggregates")
        raise HTTPException(
            status_code=503,
            detail="Cannot update transaction aggregates",
        ) from exc

    return TransactionAcceptedResponse(
        transaction_id=tx.transaction_id,
        status="ACCEPTED",
        accepted_at=datetime.now(timezone.utc),
    )
