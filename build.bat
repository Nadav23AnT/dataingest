@echo off
cd /d "%~dp0"
rem A fresh environment of its own, so test tools and other extras stay out of the binary.
py -3 -m venv --clear .venv-build || exit /b 1
.venv-build\Scripts\python -m pip install -r requirements.txt pyinstaller || exit /b 1
.venv-build\Scripts\python tools\third_party_licenses.py build\licenses\THIRD-PARTY-LICENSES.txt || exit /b 1
.venv-build\Scripts\pyinstaller --noconfirm --clean --onefile --windowed --name Siftgrove ^
  --add-data "app\static;app\static" ^
  --add-data "LICENSE;." --add-data "NOTICE;." ^
  --add-data "build\licenses\THIRD-PARTY-LICENSES.txt;." ^
  --exclude-module readline --additional-hooks-dir packaging\hooks ^
  --collect-submodules uvicorn --collect-data docx --collect-data pptx ^
  launcher.py || exit /b 1
.venv-build\Scripts\python tools\check_binary.py dist\Siftgrove.exe || exit /b 1
echo.
echo Built: dist\Siftgrove.exe
