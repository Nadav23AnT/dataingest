@echo off
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv || exit /b 1
  .venv\Scripts\python -m pip install -r requirements.txt || exit /b 1
)
.venv\Scripts\python -m pip install pyinstaller || exit /b 1
.venv\Scripts\pyinstaller --noconfirm --clean --onefile --windowed --name DataIngest ^
  --add-data "app\static;app\static" ^
  --collect-submodules uvicorn --collect-data docx --collect-data pptx ^
  launcher.py || exit /b 1
echo.
echo Built: dist\DataIngest.exe
