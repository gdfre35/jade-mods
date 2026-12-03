#!/usr/bin/env bash
# Cross-compila o detector da ferramenta de modelo para Windows.
set -euo pipefail
BASE="$(cd "$(dirname "$0")" && pwd)"
cd "$BASE"
clang --target=x86_64-pc-windows-gnu -shared -O2 -w -nostdlib \
    -DJADE_MODEL_PROBE \
    -I"$BASE/winshim" -I/usr/include/wine/windows \
    -Wl,-e,DllMain model_probe.c winshim/shim.c \
    -L/usr/lib/wine/x86_64-windows -lws2_32 -lkernel32 -lmsvcrt \
    -o jade_model_probe.dll
echo "OK: jade_model_probe.dll"
