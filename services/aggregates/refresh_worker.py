import time

from redis.exceptions import ResponseError

from .aggregates import (
    refresh_redis_from_database,
    update_aggregates_for_transaction
)

from .redis_storage import (
    AGGREGATES_CONSUMER,
    AGGREGATES_GROUP,
    AGGREGATES_READY_KEY,
    AGGREGATES_STREAM,
    redis_client
)


REFRESH_INTERVAL = 60
READ_BATCH_SIZE = 50
READ_BLOCK_MS = 1000


def ensure_consumer_group():
    """Создаёт группу потребителей Redis Stream."""

    try:
        redis_client.xgroup_create(
            AGGREGATES_STREAM,
            AGGREGATES_GROUP,
            id="0-0",
            mkstream=True
        )

    except ResponseError as error:
        if "BUSYGROUP" not in str(error):
            raise


def read_stream_events():
    """Сначала получает необработанные, затем новые события."""

    pending = redis_client.xreadgroup(
        AGGREGATES_GROUP,
        AGGREGATES_CONSUMER,
        {AGGREGATES_STREAM: "0-0"},
        count=READ_BATCH_SIZE
    )

    if pending:
        return pending

    return redis_client.xreadgroup(
        AGGREGATES_GROUP,
        AGGREGATES_CONSUMER,
        {AGGREGATES_STREAM: ">"},
        count=READ_BATCH_SIZE,
        block=READ_BLOCK_MS
    )


def process_stream_events(events):
    """Обрабатывает события и подтверждает получение."""

    for stream_name, messages in events:
        for message_id, fields in messages:

            update_aggregates_for_transaction(fields)

            with redis_client.pipeline(transaction=True) as pipe:
                pipe.xack(
                    stream_name,
                    AGGREGATES_GROUP,
                    message_id
                )
                pipe.xdel(stream_name, message_id)
                pipe.execute()


def run_refresh_worker():
    """Запускает фоновое обновление агрегатов."""

    redis_client.delete(AGGREGATES_READY_KEY)

    ensure_consumer_group()

    # Первоначальная загрузка.
    refresh_redis_from_database()

    redis_client.set(
        AGGREGATES_READY_KEY,
        "1",
        ex=30
    )

    next_refresh = time.monotonic() + REFRESH_INTERVAL

    print("Aggregates worker started", flush=True)

    while True:
        try:
            events = read_stream_events()

            if events:
                process_stream_events(events)

        except Exception as error:
            print(
                f"Ошибка обработки агрегатов: {error}",
                flush=True
            )
            time.sleep(1)

        try:
            redis_client.set(
                AGGREGATES_READY_KEY,
                "1",
                ex=30
            )

        except Exception as error:
            print(f"Ошибка Redis: {error}", flush=True)

        if time.monotonic() >= next_refresh:
            try:
                refresh_redis_from_database()

            except Exception as error:
                print(
                    f"Ошибка обновления из PostgreSQL: {error}",
                    flush=True
                )

            next_refresh = time.monotonic() + REFRESH_INTERVAL


if __name__ == "__main__":
    run_refresh_worker()
