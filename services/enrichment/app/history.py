"""История версий компании и изменения её полей."""
from typing import Annotated

from fastapi import APIRouter, Path
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from platform_common.errors import INN_PATTERN, ApiError

from .store import connect, fetch_dicts, pg

router = APIRouter()

SERVICE = {"id", "valid_from", "valid_to", "is_current", "attrs_hash"}


def diff_versions(prev: dict | None, cur: dict) -> list[dict]:
    if prev is None:
        return []
    keys = sorted((set(prev) | set(cur)) - SERVICE)
    return [{"field": k, "old": prev.get(k), "new": cur.get(k)} for k in keys if prev.get(k) != cur.get(k)]


@router.get("/v1/internal/companies/{inn}/history")
def company_history(inn: Annotated[str, Path(pattern=INN_PATTERN)]):
    try:
        conn = connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM company_versions WHERE inn = %s ORDER BY valid_from, id", (inn,))
                rows = fetch_dicts(cur)
        finally:
            conn.close()
    except pg.Error:
        raise ApiError(503, "SERVICE_UNAVAILABLE", "База данных недоступна") from None
    if not rows:
        raise ApiError(404, "COMPANY_NOT_FOUND", f"Компания {inn} не найдена")
    versions, prev = [], None
    for r in rows:
        versions.append({
            "validFrom": r["valid_from"], "validTo": r["valid_to"], "isCurrent": r["is_current"],
            "changedFields": diff_versions(prev, r),
            "attrs": {k: v for k, v in r.items() if k not in SERVICE},
        })
        prev = r
    return JSONResponse(content=jsonable_encoder({"inn": inn, "versionsCount": len(versions), "versions": versions}))
