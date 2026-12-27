#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  echo "Ambiente Python ausente. Consulte README.md para instalar as dependências." >&2
  exit 1
fi
if [[ ! -f dist/index.html ]]; then
  echo "Interface ausente. Execute npm run build conforme README.md." >&2
  exit 1
fi
exec .venv/bin/python backend/app.py
