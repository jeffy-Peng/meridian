$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$Python = if ($env:MERIDIAN_VALIDATION_PYTHON) { $env:MERIDIAN_VALIDATION_PYTHON } elseif (Test-Path $VenvPython) { $VenvPython } else { "python" }

Push-Location $ProjectRoot
try {
  & $Python -m unittest discover -s tests -p "test_*.py"
  if ($LASTEXITCODE -ne 0) { throw "Security regression tests failed." }

  & $Python -m compileall -q app.py main.py meridian intelligence
  if ($LASTEXITCODE -ne 0) { throw "Python compilation failed." }

  node --check public/app.js
  if ($LASTEXITCODE -ne 0) { throw "Frontend syntax check failed." }

  & $Python -m pip_audit -r requirements.txt --no-deps --disable-pip --progress-spinner off
  if ($LASTEXITCODE -ne 0) { throw "Dependency audit found a vulnerability or could not complete." }

  # B608 is reviewed separately because this project builds placeholder counts and
  # WHERE clauses from fixed internal fragments while binding every external value.
  & $Python -m bandit -q -r main.py app.py meridian intelligence -x tests -ll -s B608
  if ($LASTEXITCODE -ne 0) { throw "Bandit found a medium or high severity issue." }

  Write-Host "[security] Automated security checks passed. Review any new dynamic SQL composition during code review."
}
finally {
  Pop-Location
}
