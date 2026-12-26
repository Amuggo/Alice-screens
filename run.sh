#!/usr/bin/env bash
# Запуск Alice Screens. Все аргументы передаются программе: ./run.sh --window, ./run.sh --demo, ./run.sh --list
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
if [ ! -x .venv/bin/python ]; then
  echo "Первый запуск: создаю окружение .venv ..."
  # --system-site-packages нужен, чтобы виден был системный python3-gobject (окно на GTK)
  python3 -m venv --system-site-packages .venv
  .venv/bin/pip install -q -r requirements.txt
fi
exec .venv/bin/python -m alice_screens "$@"
