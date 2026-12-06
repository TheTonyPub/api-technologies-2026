"""Доступ к данным Client Info (владелец: Савелий)."""
import json
import logging
import os

import psycopg
import redis
from psycopg.rows import dict_row
from redis.backoff import NoBackoff
from redis.retry import Retry

from platform_common.errors import ApiError
from platform_common.mapping import snapshot_version, to_company_info

from .config import settings

log = logging.getLogger(__name__)

REDIS_ENABLED = os.getenv("REDIS_ENABLED", "true").lower() in ("true", "1", "yes")

if REDIS_ENABLED:
    cache = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.15,
                                socket_timeout=0.15, retry=Retry(NoBackoff(), 0))
else:
    cache = None


def get_company_info(inn: str) -> tuple[dict | None, str]:
    """Сверить версию карточки с PostgreSQL. Ошибка Redis считается промахом."""
    key = f"company:{inn}"
    cached = None

    if REDIS_ENABLED and cache is not None:
        try:
            raw = cache.get(key)
            if raw is not None:
                doc = json.loads(raw)
                if isinstance(doc, dict) and doc.get("inn") == inn and "_snapshotVersion" in doc:
                    cached = doc
        except (redis.RedisError, ValueError):
            log.warning("Не удалось прочитать карточку из Redis")

    try:
        with psycopg.connect(settings.database_url, connect_timeout=2, row_factory=dict_row) as conn:
            if cached is not None:
                version = conn.execute("SELECT data_as_of FROM company_snapshot WHERE inn = %s", (inn,)).fetchone()
                if version is None:
                    return None, "MISS"
                if cached.pop("_snapshotVersion") == snapshot_version(version["data_as_of"]):
                    return cached, "HIT"
            row = conn.execute("SELECT * FROM company_snapshot WHERE inn = %s", (inn,)).fetchone()
    except psycopg.Error:
        raise ApiError(503, "SERVICE_UNAVAILABLE", "База данных недоступна") from None

    if row is None:
        return None, "MISS"
    doc = to_company_info(row)

    if REDIS_ENABLED and cache is not None:
        try:
            cached_doc = {**doc, "_snapshotVersion": snapshot_version(row["data_as_of"])}
            cache.set(key, json.dumps(cached_doc, ensure_ascii=False), ex=settings.cache_ttl_seconds, nx=True)
        except redis.RedisError:
            log.warning("Не удалось записать карточку в Redis")

    return doc, "MISS"