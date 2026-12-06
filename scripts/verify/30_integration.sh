#!/usr/bin/env bash
set -euo pipefail
PYTHON=${VERIFY_PYTHON:-python}
exec "$PYTHON" -X utf8 "$(dirname "${BASH_SOURCE[0]}")/run.py" 30_integration
