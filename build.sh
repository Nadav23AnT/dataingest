#!/usr/bin/env bash
# Build a single-file Siftgrove binary for Linux or macOS into dist/.
set -e
cd "$(dirname "$0")"
# A fresh environment of its own, so test tools and other extras stay out of the binary.
python3 -m venv --clear .venv-build
.venv-build/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller
.venv-build/bin/python tools/third_party_licenses.py build/licenses/THIRD-PARTY-LICENSES.txt
.venv-build/bin/pyinstaller --noconfirm --clean --onefile --name Siftgrove \
  --add-data "app/static:app/static" \
  --add-data "LICENSE:." --add-data "NOTICE:." \
  --add-data "build/licenses/THIRD-PARTY-LICENSES.txt:." \
  --exclude-module readline --additional-hooks-dir packaging/hooks \
  --collect-submodules uvicorn --collect-data docx --collect-data pptx \
  launcher.py
.venv-build/bin/python tools/check_binary.py dist/Siftgrove
echo "Built: dist/Siftgrove"
