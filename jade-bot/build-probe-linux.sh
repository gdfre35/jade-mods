#!/usr/bin/env bash
# Detector passivo usado somente pelo bot (sem sons, sem daemon).
set -euo pipefail
cd "$(dirname "$0")"
${CC:-gcc} -shared -fPIC -O2 -Wall -Wextra -pthread -DJADE_BOT_PROBE \
    -o jade_bot_probe.so bot_probe.c -ldl
echo "OK: jade_bot_probe.so"
