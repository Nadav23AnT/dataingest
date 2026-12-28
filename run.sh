#!/usr/bin/env bash
# Run DataIngest from source on Linux or macOS.  ./run.sh [--browser]
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
exec .venv/bin/python -m app.main "$@"
