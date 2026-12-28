@echo off
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv || exit /b 1
)
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt || exit /b 1
.venv\Scripts\python -m app.main %*
