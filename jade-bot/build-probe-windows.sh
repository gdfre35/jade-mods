#!/usr/bin/env bash
# Cross-compila o detector do bot para Windows (Linux com clang + Wine headers).
set -euo pipefail
BASE="$(cd "$(dirname "$0")" && pwd)"
cd "$BASE"
clang --target=x86_64-pc-windows-gnu -shared -O2 -Wall -nostdlib \
    -DJADE_BOT_PROBE \
    -I"$BASE/winshim" -I/usr/include/wine/windows \
    -Wl,-e,DllMain bot_probe.c winshim/shim.c \
    -L/usr/lib/wine/x86_64-windows -lws2_32 -lkernel32 -lmsvcrt \
    -o jade_bot_probe.dll
echo "OK: jade_bot_probe.dll"
