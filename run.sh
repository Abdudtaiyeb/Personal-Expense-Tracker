#!/usr/bin/env bash
set -e
cd -- "$(dirname -- "$0")"
if ! test -x .venv/bin/python; then
  echo "Create the personal tracker virtual environment first (see README.md)."
  exit 1
fi
exec .venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8502 --browser.gatherUsageStats false
