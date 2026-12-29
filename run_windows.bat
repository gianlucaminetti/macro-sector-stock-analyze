@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if errorlevel 1 (
    echo Python Launcher non trovato. Installare Python 3.12 da python.org.
    pause
    exit /b 1
  )
  echo Creazione ambiente virtuale Python 3.12...
  py -3.12 -m venv .venv
  if errorlevel 1 goto :error
)

set "VENV_PY=.venv\Scripts\python.exe"
"%VENV_PY%" -c "import app.main, yaml, fastapi, sqlalchemy, uvicorn" >nul 2>nul
if errorlevel 1 (
  echo Installazione dipendenze...
  "%VENV_PY%" -m ensurepip --upgrade
  "%VENV_PY%" -m pip install --upgrade pip
  "%VENV_PY%" -m pip install -r requirements.txt
  if errorlevel 1 goto :error
)

if not exist ".env" copy ".env.example" ".env" >nul
if not defined FINANCE_TOOLS_HOME set "FINANCE_TOOLS_HOME=D:\Documenti\ChatGPT\FINANCE_TOOLS_DASHBOARD"
set "SERVICE_CONTROL=%FINANCE_TOOLS_HOME%\service_control.py"
if not exist "%SERVICE_CONTROL%" (
  echo Gestore comune non trovato: "%SERVICE_CONTROL%"
  goto :error
)
"%VENV_PY%" "%SERVICE_CONTROL%" restart --manifest "%~dp0local-service.json" --open-browser
if errorlevel 1 goto :error
exit /b 0

:error
echo Avvio non riuscito. Controllare i messaggi sopra.
pause
exit /b 1
