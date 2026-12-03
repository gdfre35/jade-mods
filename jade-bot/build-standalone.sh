#!/usr/bin/env bash
# Gera um unico executavel: dist/jade-bot
set -euo pipefail
BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$BASE"

echo "[1/3] Compilando detector do bot..."
bash "$BASE/build-probe-linux.sh"

echo "[2/3] Preparando PyInstaller..."
if command -v pyinstaller >/dev/null 2>&1; then
    PYI="$(command -v pyinstaller)"
else
    VENV="$BASE/.build-venv"
    if [ -x "$VENV/bin/pyinstaller" ]; then
        PYI="$VENV/bin/pyinstaller"
    else
        [ -d "$VENV" ] || python3 -m venv "$VENV"
        "$VENV/bin/pip" install --quiet pyinstaller
        PYI="$VENV/bin/pyinstaller"
    fi
fi

"$PYI" --onefile --clean --noconfirm \
    --name jade-bot \
    --add-data "bot-settings.json:." \
    --add-data "jade_bot_probe.so:." \
    --hidden-import=jade_bot \
    --hidden-import=injetar_windows \
    --hidden-import=injetar_linux \
    "$BASE/bot_app.py" \
    --distpath "$BASE/dist" \
    --workpath "$BASE/build" \
    --specpath "$BASE"

chmod +x "$BASE/dist/jade-bot"
echo "OK: $BASE/dist/jade-bot"
