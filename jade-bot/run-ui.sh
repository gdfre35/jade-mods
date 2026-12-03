#!/usr/bin/env bash
# Abre a interface grafica de configuracao do jade-bot (GTK3).
set -euo pipefail
BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$BASE"
exec python3 "$BASE/jade_bot_ui.py" "$@"
