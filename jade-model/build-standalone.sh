#!/usr/bin/env bash
# Gera um unico executavel: dist/jade-model
set -euo pipefail
BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$BASE"

echo "[1/3] Compilando detector..."
bash "$BASE/build-probe-linux.sh"

# Em sistemas sem libtk8.6.so no loader, usa a copia local para o PyInstaller
# encontrar o Tkinter e empacotar os dados do Tk no executavel.
TK_LIB="$BASE/.tk-runtime/usr/lib"
if [ -d "$TK_LIB" ]; then
    export LD_LIBRARY_PATH="$TK_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export TK_LIBRARY="$TK_LIB/tk8.6"
fi

echo "[2/3] Preparando PyInstaller/UnityPy/Pillow..."
VENV="$BASE/.build-venv"
[ -d "$VENV" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install --quiet pyinstaller UnityPy Pillow numpy scipy pyfqmr
PYI="$VENV/bin/pyinstaller"

"$PYI" --onefile --clean --noconfirm \
    --name jade-model \
    --paths "$BASE/vendor" \
    --add-data "model-settings.txt:." \
    --add-data "jade_model_probe.so:." \
    --hidden-import=injetar_model \
    --hidden-import=model_patcher \
    --hidden-import=UnityPy \
    --hidden-import=numpy \
    --hidden-import=scipy.spatial \
    --hidden-import=pyfqmr \
    --hidden-import=PIL.Image \
    --hidden-import=tkinter.filedialog \
    --hidden-import=tkinter.messagebox \
    --hidden-import=tkinter.scrolledtext \
    --collect-all=UnityPy \
    --collect-all=numpy \
    --collect-all=pyfqmr \
    "$BASE/jade_model_tool.py" \
    --distpath "$BASE/dist" \
    --workpath "$BASE/build" \
    --specpath "$BASE"

chmod +x "$BASE/dist/jade-model"
echo "OK: $BASE/dist/jade-model"
