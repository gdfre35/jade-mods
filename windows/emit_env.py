#!/usr/bin/env python3
"""Converte jade-settings.json em variaveis de ambiente para os launchers.

Uso:
    eval "$(python3 emit_env.py sh)"     # Linux/macOS
    python3 emit_env.py bat > env.bat    # Windows
Valores ja definidos pelo usuario nao sao sobrescritos.
"""

import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(BASE, "jade-settings.json")

MAP = {
    "poll_ms": "JADE_SOUND_POLL_MS",
    "debounce_ms": "JADE_SOUND_DEBOUNCE_MS",
    "slot_cooldown_ms": "JADE_SOUND_SLOT_COOLDOWN_MS",
    "mouse_rate_divisor": "JADE_SOUND_MOUSE_RATE_DIVISOR",
    "start_delay": "JADE_SOUND_START_DELAY",
    "enable_mouse_rate": "JADE_SOUND_ENABLE_MOUSE_RATE",
    "require_rising": "JADE_SOUND_REQUIRE_RISING",
    "enable_auto_attack": "JADE_SOUND_ENABLE_AUTO_ATTACK",
    "enable_deaths": "JADE_SOUND_ENABLE_DEATHS",
    "auto_attack_cooldown_ms": "JADE_SOUND_AUTO_ATTACK_COOLDOWN_MS",
    "death_cooldown_ms": "JADE_SOUND_DEATH_COOLDOWN_MS",
    "mob_scan_ms": "JADE_SOUND_MOB_SCAN_MS",
    "debug": "JADE_SOUND_DEBUG",
}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "sh"
    try:
        with open(SETTINGS, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return
    for key, env in MAP.items():
        if key not in data:
            continue
        value = data[key]
        if isinstance(value, bool):
            value = "1" if value else "0"
        else:
            value = str(value)
        if mode == "sh":
            print(f'export {env}="${{{env}:-{value}}}"')
        elif mode == "bat":
            print(f'if not defined {env} set {env}={value}')
        else:
            raise SystemExit(f"modo desconhecido: {mode}")


if __name__ == "__main__":
    main()
