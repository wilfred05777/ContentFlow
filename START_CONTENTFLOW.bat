@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo ContentFlow virtual environment is missing. See README.md for setup.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, playwright, openpyxl, defusedxml" >nul 2>&1
if errorlevel 1 (
    echo ContentFlow dependencies are missing. Install requirements.txt in .venv.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" dashboard.py --open %*
set "CONTENTFLOW_EXIT=%errorlevel%"
if not "%CONTENTFLOW_EXIT%"=="0" (
    echo ContentFlow stopped with startup error %CONTENTFLOW_EXIT%.
    pause
)
exit /b %CONTENTFLOW_EXIT%
