#!/usr/bin/env bash
# Compila o detector para Linux/Wine (LD_PRELOAD).
set -euo pipefail
cd "$(dirname "$0")"
${CC:-gcc} -shared -fPIC -O2 -Wall -Wextra -pthread -o jade_sound.so jade_sound.c -ldl
echo "OK: jade_sound.so"
