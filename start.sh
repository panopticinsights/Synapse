#!/usr/bin/env bash
# Запуск Synapse на Linux/macOS из папки проекта.
set -e
cd "$(dirname "$0")"
if [ -x ".venv/bin/python" ]; then
  exec .venv/bin/python app.py "$@"
fi
exec python3 app.py "$@"
