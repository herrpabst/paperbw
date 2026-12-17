@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if errorlevel 1 goto :error
)

".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :error
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean paperbw.spec
if errorlevel 1 goto :error
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcut.ps1" -Executable "%~dp0dist\PaperB&W.exe"
if errorlevel 1 goto :error

echo.
echo Fertig: "%~dp0dist\PaperB&W.exe"
echo Eine Verknuepfung wurde auf dem Desktop erstellt.
pause
exit /b 0

:error
echo.
echo Build fehlgeschlagen. Bitte die obige Fehlermeldung pruefen.
pause
exit /b 1
