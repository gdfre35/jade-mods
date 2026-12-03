#!/usr/bin/env python3
"""Configuracao compartilhada do jade-bot.

Usada pela interface grafica (jade_bot_ui.py) para ler/gravar o mesmo
`bot-settings.json` que o bot (bot_app.py) consome. Tambem concentra os
padroes e a validacao, evitando divergencia entre as duas partes.
"""

import json
import os
import sys

IS_WIN = sys.platform == "win32"
BASE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_ENV = "JADE_BOT_SETTINGS"

# Valores padrao. Este dicionario e a fonte unica da verdade.
DEFAULTS = {
    "hotkey": "F9",
    "state_path": "",
    "e_interval_s": 5.0,
    "q_hp_percent": 50,
    "q_cooldown_s": 3.0,
    "approach_range": 3.2,
    "calibrate_seconds": 1.2,
    "reclick": True,
    "sweep": True,
    "farm_radius": 30.0,
    "collect": True,
    "collect_items": "",
    "attack_button": "right",
    "return_on_death": True,
    "return_timeout_s": 180.0,
    "auto_focus": False,
    "unstuck": True,
    "unstuck_seconds": 3.0,
    "game_exe": "",
    "launch": "attach",
}

# "attach": espera o jogo abrir (Steam/Proton/manual) e injeta o detector.
# "wine": abre o jogo com Wine nativo + LD_PRELOAD (comportamento antigo).
LAUNCH_MODES = ("attach", "wine")

# Botao do mouse usado para atacar.
ATTACK_BUTTONS = ("right", "left")

# chave -> (minimo, maximo, passo, casas decimais)
NUMERIC = {
    "e_interval_s": (0.5, 120.0, 0.5, 1),
    "q_hp_percent": (0.0, 100.0, 1.0, 0),
    "q_cooldown_s": (0.0, 120.0, 0.5, 1),
    "approach_range": (0.5, 30.0, 0.1, 1),
    "calibrate_seconds": (0.2, 10.0, 0.1, 1),
    "farm_radius": (0.0, 500.0, 1.0, 0),
    "return_timeout_s": (10.0, 1800.0, 10.0, 0),
    "unstuck_seconds": (1.0, 30.0, 0.5, 1),
}

BOOL_KEYS = ("reclick", "sweep", "collect", "return_on_death", "auto_focus", "unstuck")

# Chaves de recursos removidos (overlay antigo). Sao descartadas ao salvar.
REMOVED_KEYS = ("overlay", "font_scale")

HOTKEYS = (
    ["F%d" % i for i in range(1, 13)]
    + ["INSERT", "DELETE", "HOME", "END", "PGUP", "PGDN", "SPACE", "BACKSPACE"]
    + [chr(c) for c in range(ord("A"), ord("Z") + 1)]
    + [str(d) for d in range(10)]
)


def settings_path():
    """Caminho efetivo do bot-settings.json (respeita JADE_BOT_SETTINGS)."""
    return os.environ.get(SETTINGS_ENV) or os.path.join(BASE, "bot-settings.json")


def load(path=None):
    """Le o JSON e mescla com os padroes. Nunca lanca excecao por arquivo ruim."""
    path = path or settings_path()
    data = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if isinstance(raw, dict):
            data = raw
    except (OSError, ValueError):
        data = {}
    merged = dict(DEFAULTS)
    for key, value in data.items():
        merged[key] = value
    return merged


def validate(data):
    """Normaliza e valida. Retorna (config_limpa, lista_de_erros)."""
    clean = dict(DEFAULTS)
    errors = []

    hotkey = str(data.get("hotkey") or DEFAULTS["hotkey"]).strip().upper()
    if hotkey not in HOTKEYS:
        errors.append("atalho invalido: %r" % (data.get("hotkey"),))
    else:
        clean["hotkey"] = hotkey

    for key in ("state_path", "game_exe", "collect_items"):
        value = data.get(key, DEFAULTS[key])
        clean[key] = "" if value is None else str(value).strip()

    attack_button = str(data.get("attack_button")
                        or DEFAULTS["attack_button"]).strip().lower()
    if attack_button not in ATTACK_BUTTONS:
        errors.append("attack_button invalido: %r (use right ou left)"
                      % (data.get("attack_button"),))
    else:
        clean["attack_button"] = attack_button

    launch = str(data.get("launch") or DEFAULTS["launch"]).strip().lower()
    if launch not in LAUNCH_MODES:
        errors.append("launch invalido: %r (use attach ou wine)" % (data.get("launch"),))
    else:
        clean["launch"] = launch

    for key, (low, high, _step, digits) in NUMERIC.items():
        try:
            value = float(data.get(key, DEFAULTS[key]))
        except (TypeError, ValueError):
            errors.append("%s nao e um numero: %r" % (key, data.get(key)))
            continue
        if not (low <= value <= high):
            errors.append("%s fora de %g..%g: %g" % (key, low, high, value))
            continue
        clean[key] = round(value, digits) if digits else int(round(value))

    for key in BOOL_KEYS:
        value = data.get(key, DEFAULTS[key])
        if isinstance(value, bool):
            clean[key] = value
        elif isinstance(value, str):
            clean[key] = value.strip().lower() not in ("", "0", "false", "no", "off")
        else:
            clean[key] = bool(value)

    return clean, errors


def save(path, data):
    """Valida e grava de forma atomica. Levanta ValueError se houver erro."""
    clean, errors = validate(data)
    if errors:
        raise ValueError("\n".join(errors))
    for key in REMOVED_KEYS:
        clean.pop(key, None)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(clean, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)
    return clean


def read_state(path):
    """Le o arquivo de estado publicado pelo detector (best-effort)."""
    out = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            parts = fh.read().split()
    except OSError:
        return out
    for part in parts:
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        try:
            out[key] = float(value)
        except ValueError:
            out[key] = value
    return out


def default_state_path():
    # Espelha o que o detector/bot usam por padrao.
    if IS_WIN:
        temp = os.environ.get("TEMP") or os.environ.get("TMP") or os.path.expanduser("~")
        return os.path.join(temp, "jade-bot-state.txt")
    return os.path.join(os.path.expanduser("~"), ".jade-bot", "bot_state.txt")
