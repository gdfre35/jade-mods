#!/usr/bin/env python3
"""Aplicacao separada do bot de farm do Project Jade.

Nao depende do mod de som: injeta seu proprio detector passivo (sem audio),
le o estado publicado por ele e envia teclado/mouse somente para a janela do
jogo. Nada e enviado a servidores.

Uso: python3 bot_app.py   (ou o executavel gerado em dist/)
"""

import argparse
import ctypes
import ctypes.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

IS_WIN = sys.platform == "win32"
MEIPASS = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.dirname(os.path.abspath(__file__))
USERDIR = os.environ.get("JADE_BOT_USERDIR") or os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    if IS_WIN else os.path.expanduser("~"),
    ".jade-bot",
)
LIBNAME = "jade_bot_probe.dll" if IS_WIN else "jade_bot_probe.so"
GAME_EXE_NAME = "Project Jade MMO.exe"
SETTINGS_PATH = os.environ.get("JADE_BOT_SETTINGS") or os.path.join(
    BASE, "bot-settings.json")


def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


CFG = load_settings()


def _default_state_path():
    # No Windows o detector injetado usa %TEMP%\jade-bot-state.txt quando o
    # processo do jogo nao herda o ambiente do bot (caso de injecao). Manter o
    # mesmo padrao evita o bot ler um arquivo que o detector nao escreve.
    if IS_WIN:
        temp = os.environ.get("TEMP") or os.environ.get("TMP") or USERDIR
        return os.path.join(temp, "jade-bot-state.txt")
    return os.path.join(USERDIR, "bot_state.txt")


STATE = CFG.get("state_path") or _default_state_path()
HOTKEY = str(CFG.get("hotkey") or "F9").strip().upper()
# Linux: "attach" espera o jogo aberto (Steam/Proton) e injeta; "wine" abre
# o jogo com Wine nativo + LD_PRELOAD (comportamento antigo).
LAUNCH = str(CFG.get("launch") or "attach").strip().lower()

# O jade_bot le as configuracoes do ambiente na importacao.
os.environ.setdefault("JADE_BOT_SETTINGS", SETTINGS_PATH)
os.environ["JADE_SOUND_BOT_STATE"] = STATE
os.environ["JADE_SOUND_BOT_E_INTERVAL"] = str(CFG.get("e_interval_s", 5))
os.environ["JADE_SOUND_BOT_Q_HP_PERCENT"] = str(CFG.get("q_hp_percent", 50))
os.environ["JADE_SOUND_BOT_Q_COOLDOWN"] = str(CFG.get("q_cooldown_s", 3))
os.environ["JADE_SOUND_BOT_RANGE"] = str(CFG.get("approach_range", 3.2))
os.environ["JADE_SOUND_BOT_CALIBRATE_SECONDS"] = str(
    CFG.get("calibrate_seconds", 1.2))
os.environ["JADE_SOUND_BOT_RECLICK"] = str(CFG.get("reclick", True))
os.environ["JADE_SOUND_BOT_SWEEP"] = str(CFG.get("sweep", True))
os.environ["JADE_SOUND_BOT_FARM_RADIUS"] = str(CFG.get("farm_radius", 30))
os.environ["JADE_SOUND_BOT_COLLECT"] = str(CFG.get("collect", True))
os.environ["JADE_SOUND_BOT_COLLECT_ITEMS"] = str(CFG.get("collect_items", "") or "")
os.environ["JADE_SOUND_BOT_ATTACK_BUTTON"] = str(CFG.get("attack_button", "right"))
os.environ["JADE_SOUND_BOT_RETURN_ON_DEATH"] = str(
    CFG.get("return_on_death", True))
os.environ["JADE_SOUND_BOT_RETURN_TIMEOUT"] = str(
    CFG.get("return_timeout_s", 180))
os.environ["JADE_SOUND_BOT_AUTO_FOCUS"] = str(CFG.get("auto_focus", False))
os.environ["JADE_SOUND_BOT_UNSTUCK"] = str(CFG.get("unstuck", True))
os.environ["JADE_SOUND_BOT_UNSTUCK_SECONDS"] = str(CFG.get("unstuck_seconds", 3))
os.environ["JADE_SOUND_BOT_CMD"] = STATE + ".cmd"
os.environ.setdefault("JADE_SOUND_MOB_SCAN_MS", "300")
os.environ.setdefault("JADE_SOUND_DEBUG", "0")

import jade_bot  # noqa: E402  (importado depois dos env acima)


def log(msg):
    print("[jade-bot] %s" % msg, flush=True)


def ensure_probe():
    """Extrai o detector do bot para a pasta do usuario."""
    os.makedirs(USERDIR, exist_ok=True)
    src = os.path.join(MEIPASS, LIBNAME)
    dst = os.path.join(USERDIR, LIBNAME)
    if os.path.isfile(src):
        shutil.copy2(src, dst)
    if not os.path.isfile(dst):
        raise FileNotFoundError("detector do bot: %s" % dst)
    return dst


def _version_key(path):
    match = re.search(r"v(\d+(?:\.\d+)+)", path)
    if match:
        return tuple(int(part) for part in match.group(1).split("."))
    return (0,)


def find_game_exe():
    explicit = os.environ.get("JADE_GAME_EXE") or CFG.get("game_exe") or ""
    if explicit and os.path.isfile(explicit):
        return explicit
    if IS_WIN:
        roots = [
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                         "Project Jade", "Game"),
            os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                         "Project Jade", "Game"),
            r"C:\Project Jade\Game",
        ]
    else:
        root = os.path.join(os.environ.get("WINEPREFIX", os.path.expanduser("~/.wine")),
                            "drive_c", "Project Jade", "Game")
        roots = [root]
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for cur, _, files in os.walk(root):
            if GAME_EXE_NAME in files:
                found.append(os.path.join(cur, GAME_EXE_NAME))
    if not found:
        return ""
    found.sort(key=lambda p: (_version_key(p), os.path.getmtime(p)))
    return found[-1]


def game_running():
    if IS_WIN:
        try:
            import injetar_windows as inj
            pid, _ = inj.find_game()
            return bool(pid)
        except Exception:
            return False
    try:
        inp = jade_bot.Input()
        return bool(inp.find_game_window())
    except Exception:
        return False


def launch_game(lib_path):
    exe = find_game_exe()
    if not exe:
        log("ERRO: nao achei '%s'. Defina game_exe em bot-settings.json "
            "ou JADE_GAME_EXE." % GAME_EXE_NAME)
        return None
    env = os.environ.copy()
    if IS_WIN:
        return subprocess.Popen([exe], cwd=os.path.dirname(exe), env=env)
    # PyInstaller troca LD_LIBRARY_PATH; isso quebra o Wine.
    env.pop("LD_LIBRARY_PATH", None)
    env["LD_PRELOAD"] = lib_path + (
        ":" + env["LD_PRELOAD"] if env.get("LD_PRELOAD") else "")
    log("iniciando jogo com detector do bot: %s" % exe)
    return subprocess.Popen(["wine", exe], cwd=os.path.dirname(exe), env=env)


def windows_watcher(lib_path):
    """No Windows, injeta o detector em qualquer instancia do jogo."""
    import injetar_windows as inj
    seen = set()
    while True:
        time.sleep(5)
        try:
            pid, name = inj.find_game()
            if pid and pid not in seen:
                inj.inject(pid, lib_path)
                seen.add(pid)
                log("detector injetado em %s (pid %s)" % (name, pid))
        except Exception as exc:
            log("falha ao injetar: %s" % exc)


def linux_watcher(lib_path):
    """No Linux, injeta o detector no jogo ja aberto (Wine ou Steam/Proton).

    E o caminho usado quando o jogo foi iniciado pela Steam: o LD_PRELOAD do
    host nao entra no container do Proton, entao o detector e carregado com o
    gdb depois que o processo do jogo existe.
    """
    import injetar_linux as inj
    seen = set()
    warned = False
    while True:
        try:
            running = set(inj.list_game_pids())
            seen &= running
            for pid in running - seen:
                try:
                    inj.inject(pid, lib_path, STATE)
                    seen.add(pid)
                    warned = False
                    log("detector injetado no jogo (pid %s)" % pid)
                except Exception as exc:
                    if not warned:
                        log("aguardando para injetar o detector: %s" % exc)
                        warned = True
        except Exception as exc:
            if not warned:
                log("nao consegui procurar o jogo: %s" % exc)
                warned = True
        time.sleep(3)


def key_codes(name):
    n = name.upper()
    special = {
        "INSERT": (0x2D, 0xFF63), "DELETE": (0x2E, 0xFFFF),
        "HOME": (0x24, 0xFF50), "END": (0x23, 0xFF57),
        "PGUP": (0x21, 0xFF55), "PGDN": (0x22, 0xFF56),
        "SPACE": (0x20, 0x20), "BACKSPACE": (0x08, 0xFF08),
    }
    if n.startswith("F") and n[1:].isdigit() and 1 <= int(n[1:]) <= 12:
        i = int(n[1:]) - 1
        return 0x70 + i, 0xFFBE + i
    if n in special:
        return special[n]
    if len(n) == 1 and (n.isalpha() or n.isdigit()):
        return ord(n), ord(n.lower())
    return None, None


def start_hotkey(bot):
    vk, xk = key_codes(HOTKEY)
    if vk is None:
        log("atalho desconhecido: %s" % HOTKEY)
        return

    def fire():
        bot.toggle()
        log("%s: bot %s" % (HOTKEY, "LIGADO" if bot.enabled else "DESLIGADO"))

    panic_fired = {"value": False}

    def panic():
        if panic_fired["value"]:
            return
        panic_fired["value"] = True
        if bot.enabled:
            bot.stop()
        else:
            try:
                if bot.input:
                    bot.input.release_all()
            except Exception:
                pass
        log("PANICO: bot desligado e inputs liberados")

    if IS_WIN:
        user32 = ctypes.windll.user32
        panic_vks = [0x1B, 0x7B]  # Esc, F12

        def loop():
            prev = False
            down_since = 0.0
            last_fire = 0.0
            panic_since = 0.0
            while True:
                now = time.monotonic()
                cur = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                if cur and not prev:
                    down_since = now
                elif not cur and prev and down_since:
                    if now - down_since >= 0.10 and now - last_fire >= 0.5:
                        fire()
                        last_fire = now
                    down_since = 0.0
                prev = cur
                pcur = any(bool(user32.GetAsyncKeyState(k) & 0x8000)
                           for k in panic_vks)
                if pcur:
                    if not panic_since:
                        panic_since = now
                    elif now - panic_since >= 1.0:
                        panic()
                else:
                    panic_since = 0.0
                    panic_fired["value"] = False
                time.sleep(0.02)

        threading.Thread(target=loop, name="jade-bot-hotkey", daemon=True).start()
        return

    try:
        lib = ctypes.CDLL("libX11.so.6")
    except OSError:
        log("X11 indisponivel: sem atalho de teclado")
        return
    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_char)]
    lib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XKeysymToKeycode.restype = ctypes.c_uint
    dpy = lib.XOpenDisplay(None)
    if not dpy:
        log("X11 indisponivel: sem atalho de teclado")
        return
    kc = lib.XKeysymToKeycode(dpy, ctypes.c_ulong(xk))
    if not kc:
        log("keysym sem keycode para %s" % HOTKEY)
        return
    panic_kcs = [lib.XKeysymToKeycode(dpy, ctypes.c_ulong(s))
                 for s in (0xFF1B, 0xFFC9)]  # Esc, F12
    panic_kcs = [k for k in panic_kcs if k]
    keymap = (ctypes.c_char * 32)()
    ptr = ctypes.cast(keymap, ctypes.POINTER(ctypes.c_char))

    def loop():
        prev = False
        down_since = 0.0
        last_fire = 0.0
        panic_since = 0.0
        while True:
            now = time.monotonic()
            try:
                lib.XQueryKeymap(dpy, ptr)
                cur = bool(keymap.raw[kc // 8] & (1 << (kc % 8)))
                pcur = any(bool(keymap.raw[k // 8] & (1 << (k % 8)))
                           for k in panic_kcs)
            except Exception:
                cur = False
                pcur = False
            if cur and not prev:
                down_since = now
            elif not cur and prev and down_since:
                if now - down_since >= 0.10 and now - last_fire >= 0.5:
                    fire()
                    last_fire = now
                down_since = 0.0
            prev = cur
            if pcur:
                if not panic_since:
                    panic_since = now
                elif now - panic_since >= 1.0:
                    panic()
            else:
                panic_since = 0.0
                panic_fired["value"] = False
            time.sleep(0.02)

    threading.Thread(target=loop, name="jade-bot-hotkey", daemon=True).start()


def main():
    ap = argparse.ArgumentParser(description="Bot de farm independente do mod de som")
    ap.add_argument("--no-game", action="store_true",
                    help="nao tenta abrir o jogo; espera um jogo ja aberto e "
                         "injeta o detector")
    args = ap.parse_args()

    lib_path = ensure_probe()
    log("estado: %s" % STATE)
    log("atalho: %s (liga/desliga) | E=%.1fs | Q<=%.0f%%" % (
        HOTKEY, CFG.get("e_interval_s", 5), CFG.get("q_hp_percent", 50)))
    log("raio=%.0fm | ataque=%s | coleta=%s | volta ao morrer=%s" % (
        float(CFG.get("farm_radius", 30) or 0),
        "esquerdo" if str(CFG.get("attack_button", "right")).lower() == "left"
        else "direito",
        "ligada" if CFG.get("collect", True) else "desligada",
        "sim" if CFG.get("return_on_death", True) else "nao"))
    log("Programa independente: nao precisa do mod de som.")

    if IS_WIN:
        # Injeta mesmo se o jogo ja estiver aberto e reinjeta se ele reabrir.
        threading.Thread(target=windows_watcher, args=(lib_path,),
                         name="jade-bot-injetor", daemon=True).start()
        if not args.no_game and not game_running():
            if launch_game(lib_path) is None:
                return 1
    else:
        # Linux: o jogo pode ter sido aberto pela Steam/Proton, onde o
        # LD_PRELOAD do host nao chega ao processo. Nesse caso o detector e
        # injetado no jogo ja em execucao (com gdb).
        launched_here = False
        if not args.no_game:
            if game_running():
                log("jogo ja aberto: injetando o detector automaticamente")
            elif LAUNCH == "wine":
                if launch_game(lib_path) is None:
                    return 1
                launched_here = True
            else:
                log("abra o jogo pela Steam (ou use launch=wine no "
                    "bot-settings.json); o detector sera injetado sozinho")
        if not launched_here:
            threading.Thread(target=linux_watcher, args=(lib_path,),
                             name="jade-bot-injetor", daemon=True).start()

    bot = jade_bot.FarmBot()

    # Encerrar com SIGINT/SIGTERM (ex.: fechar o terminal) deve soltar as
    # teclas e o botao do mouse, para nao deixar o personagem andando sozinho.
    def _stop(_signum, _frame):
        raise SystemExit(0)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _stop)
        except (ValueError, OSError):
            pass

    start_hotkey(bot)
    try:
        while True:
            time.sleep(1)
    finally:
        bot.stop()


if __name__ == "__main__":
    sys.exit(main())
