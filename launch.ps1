$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
try {
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw 'Die Python-Umgebung fehlt. Bitte zuerst build.bat ausfuehren.'
    }
    & $python (Join-Path $root 'launcher.py')
    if ($LASTEXITCODE -ne 0) {
        throw 'PaperB&W wurde nicht gestartet. Bitte die obige Fehlermeldung pruefen.'
    }
} catch {
    Write-Host $_ -ForegroundColor Red
    Read-Host 'Zum Schliessen Eingabetaste druecken'
    exit 1
}
