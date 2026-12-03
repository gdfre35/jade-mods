#!/usr/bin/env bash
# Gera um unico executavel (dist/jade-mod) com detector, daemon, painel,
# configuracoes e sons embutidos.
set -euo pipefail
BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$BASE"

echo "[1/3] Compilando detector..."
bash "$BASE/build-linux.sh"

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

echo "[3/3] Gerando executavel unico..."
"$PYI" --onefile --clean --noconfirm \
    --name jade-mod \
    --add-data "jade_sound.so:." \
    --add-data "skill-sounds.json:." \
    --add-data "jade-settings.json:." \
    --add-data "sons/*:sons" \
    --hidden-import=skill_sound_daemon \
    \
    --hidden-import=configurador \
    --hidden-import=injetar_windows \
    "$BASE/jade_mod.py" \
    --distpath "$BASE/dist" \
    --workpath "$BASE/build" \
    --specpath "$BASE"

chmod +x "$BASE/dist/jade-mod"
echo "OK: $BASE/dist/jade-mod"
