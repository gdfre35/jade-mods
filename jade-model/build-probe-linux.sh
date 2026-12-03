#!/usr/bin/env bash
# Detector da ferramenta de modelo (sem audio, sem bot, sem mod).
set -euo pipefail
cd "$(dirname "$0")"
${CC:-gcc} -shared -fPIC -O2 -w -pthread -DJADE_MODEL_PROBE \
    -o jade_model_probe.so model_probe.c -ldl
echo "OK: jade_model_probe.so"
