#!/usr/bin/env bash
# Compila a sonda do localizador de Boss/Elite.
#   jade_boss_probe.so  -> Linux/Wine (LD_PRELOAD)
#   jade_boss_probe.dll -> Windows (opcional, se clang + headers Wine existirem)
set -euo pipefail
BASE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$BASE"

GCC="${CC:-gcc}"
if command -v "$GCC" >/dev/null 2>&1; then
  echo "==> Linux/Wine: jade_boss_probe.so"
  "$GCC" -shared -fPIC -O2 -Wall -o jade_boss_probe.so \
      jade_boss_probe.c -ldl
else
  echo "aviso: $GCC nao encontrado; pulei a versao Linux" >&2
fi

if command -v clang >/dev/null 2>&1 && [ -d /usr/include/wine/windows ]; then
  echo "==> Windows: jade_boss_probe.dll"
  clang --target=x86_64-pc-windows-gnu -shared -O2 -Wall -nostdlib \
      -Iwinshim -I/usr/include/wine/windows -Wl,-e,DllMain \
      jade_boss_probe.c winshim/shim.c winshim/dllmain.c \
      -L/usr/lib/wine/x86_64-windows -lws2_32 -lkernel32 -lmsvcrt \
      -o jade_boss_probe.dll
else
  echo "aviso: sem clang/headers do Wine; mantive a DLL existente" >&2
fi

echo "OK: $(ls -1 jade_boss_probe.so jade_boss_probe.dll 2>/dev/null | tr '\n' ' ')"
