"""В Redis ключ company:{inn}, значение это JSON карточки (platform_common.mapping.to_company_info)"""
import json
import logging
import os

import redis

from .store import fetch_dicts

log = logging.getLogger("enrichment.cache")

CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "3600"))
REDIS_URL = os.getenv("REDIS_URL") or "redis://{h}:{p}/0".format(
    h=os.getenv("REDIS_HOST", "redis"), p=os.getenv("REDIS_PORT", "6379"))
PREFIX = "company:"
REDIS_ENABLED = os.getenv("REDIS_ENABLED", "true").lower() in ("true", "1", "yes")


def _default(v):
    import datetime as dt
    if isinstance(v, dt.datetime):
        return v.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if v.tzinfo else v.isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v)


def get_redis():
    if not REDIS_ENABLED:
        return None
    return redis.Redis.from_url(REDIS_URL, socket_timeout=3, socket_connect_timeout=3)


def publish_cards(conn, r=None) -> int:
    """Кладём версионированные карточки. При ошибке Enrichment повторит прогрев."""
    if not REDIS_ENABLED:
        log.info("Redis disabled, skipping cache publish")
        return 0

    from platform_common.mapping import snapshot_version, to_company_info

    with conn.cursor() as cur:
        cur.execute("SELECT * FROM company_snapshot")
        rows = fetch_dicts(cur)
    r = r or get_redis()
    with r.pipeline(transaction=False) as pipe:
        for row in rows:
            info = to_company_info(row)
            info["_snapshotVersion"] = snapshot_version(row["data_as_of"])
            card = json.dumps(info, ensure_ascii=False, default=_default)
            pipe.set(PREFIX + row["inn"], card, ex=CACHE_TTL_SECONDS)
        pipe.execute()
    log.info("Redis: записано %d карточек, TTL %d c", len(rows), CACHE_TTL_SECONDS)
    return len(rows)


def count_keys(r=None) -> int | None:
    if not REDIS_ENABLED:
        return None
    try:
        r = r or get_redis()
        return sum(1 for _ in r.scan_iter(match=PREFIX + "*", count=500))
    except redis.RedisError:
        return None