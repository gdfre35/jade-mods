#!/usr/bin/env bash
# Abre o Project Jade com o localizador de Boss/Elite ativo (Linux/Wine).
#
# Fecha o jogo antes de usar este script: a sonda entra via LD_PRELOAD no
# momento em que o Wine inicia. O radar (overlay) tambem e iniciado.
#
#   ./jogar-com-bosses.sh
#   ./jogar-com-bosses.sh --borderless
#   ./jogar-com-bosses.sh --fullscreen
set -eu
BASE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$BASE/jade_bosses.py" play "$@"
