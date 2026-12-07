"""Тесты по контракту: Schemathesis генерирует запросы из OpenAPI и проверяет ответы."""

import schemathesis

from app.main import app

schema = schemathesis.openapi.from_asgi("/openapi.json", app)


@schema.parametrize()
def test_api_matches_contract(case):
    case.call_and_validate()
