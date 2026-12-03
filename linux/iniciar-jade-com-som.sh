#!/usr/bin/env bash
# Inicia o Project Jade (Linux/Wine) com o mod de som nas skills.
#
# Tudo e relativo a esta pasta — pode copiar o diretorio inteiro para outro PC.
# Ajustes do detector ficam em jade-settings.json (ou edite este arquivo).

set -euo pipefail
BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export WINEPREFIX="${WINEPREFIX:-$HOME/.wine}"
export JADE_SOUND_SOCKET="${JADE_SOUND_SOCKET:-/tmp/jade-sound.sock}"
mkdir -p /tmp/opencode

[ -f "$BASE/jade_sound.so" ] || bash "$BASE/build-linux.sh"

# Ajustes do painel (jade-settings.json) => variaveis de ambiente.
eval "$(python3 "$BASE/emit_env.py" sh)"

if ! pgrep -f 'skill_sound_daemon[.]py' >/dev/null 2>&1; then
  python3 "$BASE/skill_sound_daemon.py" >> /tmp/opencode/jade_sound_daemon.log 2>&1 &
fi

GAME_EXE="${JADE_GAME_EXE:-}"
if [ -z "$GAME_EXE" ] && [ -d "$WINEPREFIX/drive_c/Project Jade/Game" ]; then
  # Prefere sempre a maior versao (v0.47 > v0.46), independente do hash da pasta.
  GAME_EXE="$(find "$WINEPREFIX/drive_c/Project Jade/Game" -type f -name 'Project Jade MMO.exe' 2>/dev/null \
              | while IFS= read -r f; do
                  v="$(basename "$(dirname "$f")")"
                  case "$v" in v[0-9]*) ;; *) v="v0";; esac
                  printf '%s\t%s\n' "$v" "$f"
                done | sort -k1,1V | tail -1 | cut -f2-)"
fi
if [ -z "$GAME_EXE" ] || [ ! -f "$GAME_EXE" ]; then
  echo "ERRO: nao achei 'Project Jade MMO.exe'." >&2
  echo "Defina JADE_GAME_EXE=/caminho/para/Project Jade MMO.exe" >&2
  exit 1
fi

export LD_PRELOAD="$BASE/jade_sound.so${LD_PRELOAD:+:$LD_PRELOAD}"
cd "$(dirname "$GAME_EXE")"
exec wine "$GAME_EXE"
