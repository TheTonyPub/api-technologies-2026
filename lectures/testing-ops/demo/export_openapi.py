"""Выгружает контракт из кода: python export_openapi.py > openapi.json"""

import json

from app.main import app

print(json.dumps(app.openapi(), ensure_ascii=False, indent=2))
