$ErrorActionPreference = 'Stop'
$verifyPython = if ($env:VERIFY_PYTHON) { $env:VERIFY_PYTHON } else { 'python' }
& $verifyPython -X utf8 (Join-Path $PSScriptRoot 'run.py') 20_lint_unit
exit $LASTEXITCODE
