#!/usr/bin/env bash
# Build a single-file DataIngest binary for Linux or macOS into dist/.
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller
.venv/bin/pyinstaller --noconfirm --clean --onefile --name DataIngest \
  --add-data "app/static:app/static" \
  --collect-submodules uvicorn --collect-data docx --collect-data pptx \
  launcher.py
echo "Built: dist/DataIngest"
