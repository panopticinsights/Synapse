#!/bin/bash
cd "$(dirname "$0")" || exit 1
for PY in "./.venv/bin/python" "/opt/anaconda3/bin/python" "python3"; do
  if "$PY" -c "import telethon" >/dev/null 2>&1; then
    exec "$PY" app.py "$@"
  fi
done
echo "Не найден Python с установленным telethon."
echo "Установите: python3 -m pip install telethon"
read -r -n 1
