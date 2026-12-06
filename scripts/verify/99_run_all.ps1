$ErrorActionPreference = 'Stop'
$verifyPython = if ($env:VERIFY_PYTHON) { $env:VERIFY_PYTHON } else { 'python' }
& $verifyPython -X utf8 (Join-Path $PSScriptRoot 'run.py') 99_run_all
exit $LASTEXITCODE
