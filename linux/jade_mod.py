#!/usr/bin/env python3
"""Project Jade - mod de som em executavel unico (PyInstaller onefile).

Uso:
    jade-mod                 inicia daemon + painel + jogo
    jade-mod --config        abre somente o painel de configuracao
    jade-mod --inject        Windows: injeta a DLL no jogo ja aberto
    jade-mod --no-game       so daemon + painel (sem iniciar o jogo)
    jade-mod --no-panel      daemon + jogo, sem abrir o navegador

Todos os recursos (detector, daemon, painel, configs e sons) estao embutidos
no executavel. Na primeira execucao eles sao extraidos para uma pasta do
usuario, onde configuracoes e sons personalizados sao preservados.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser

IS_WIN = sys.platform == "win32"
MEIPASS = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
APPDIR = os.environ.get("JADE_SOUND_USERDIR") or os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    if IS_WIN else os.path.expanduser("~"),
    ".jade-mod-som",
)
LIBNAME = "jade_sound.dll" if IS_WIN else "jade_sound.so"
GAME_EXE_NAME = "Project Jade MMO.exe"

SETTINGS_ENV = {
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
    "kill_cooldown_ms": "JADE_SOUND_KILL_COOLDOWN_MS",
    "debug": "JADE_SOUND_DEBUG",
}


def resource(name):
    return os.path.join(MEIPASS, name)


def ensure_assets():
    """Extrai recursos embutidos sem apagar ajustes/sons do usuario."""
    os.makedirs(APPDIR, exist_ok=True)

    # detector: sempre atualiza (pode ter sido recompilado numa nova versao)
    lib = resource(LIBNAME)
    if os.path.isfile(lib):
        shutil.copy2(lib, os.path.join(APPDIR, LIBNAME))

    for name in ("skill-sounds.json", "jade-settings.json"):
        dst = os.path.join(APPDIR, name)
        if not os.path.isfile(dst):
            shutil.copy2(resource(name), dst)

    src_sons = resource("sons")
    dst_sons = os.path.join(APPDIR, "sons")
    os.makedirs(dst_sons, exist_ok=True)
    if os.path.isdir(src_sons):
        for name in os.listdir(src_sons):
            src = os.path.join(src_sons, name)
            dst = os.path.join(dst_sons, name)
            if os.path.isfile(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)

    return APPDIR


def setup_env(base):
    """Aponta daemon/painel para a pasta do usuario e aplica jade-settings.json."""
    os.environ["JADE_SOUND_BASE"] = base
    os.environ["JADE_SOUND_CONFIG"] = os.path.join(base, "skill-sounds.json")
    os.environ["JADE_SOUND_SETTINGS"] = os.path.join(base, "jade-settings.json")
    os.environ["JADE_SOUND_BOT_STATE"] = os.path.join(base, "bot_state.txt")
    if IS_WIN:
        os.environ.setdefault("JADE_SOUND_LOG", os.path.join(base, "jade_sound.log"))
        os.environ.setdefault("JADE_SOUND_DAEMON_LOG",
                              os.path.join(base, "jade_sound_daemon.log"))
    else:
        os.makedirs("/tmp/opencode", exist_ok=True)
        os.environ.setdefault("JADE_SOUND_SOCKET", "/tmp/jade-sound.sock")
        os.environ.setdefault("JADE_SOUND_LOG", "/tmp/opencode/jade_sound.log")
        os.environ.setdefault("JADE_SOUND_DAEMON_LOG",
                              "/tmp/opencode/jade_sound_daemon.log")
        os.environ.setdefault("WINEPREFIX", os.path.expanduser("~/.wine"))

    try:
        with open(os.path.join(base, "jade-settings.json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    for key, env in SETTINGS_ENV.items():
        if key not in data or env in os.environ:
            continue
        value = data[key]
        os.environ[env] = ("1" if value is True else "0" if value is False
                           else str(value))


def run_daemon():
    import skill_sound_daemon as daemon
    daemon.main()


def _painel_ja_ativo(port):
    """True se ja ha um painel deste mod respondendo na porta."""
    import urllib.request
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/config", timeout=1) as resp:
            return isinstance(json.load(resp).get("sounds"), dict)
    except Exception:
        return False


def run_panel(port, open_browser):
    import configurador
    from http.server import ThreadingHTTPServer
    server = None
    chosen = port
    for _ in range(10):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", chosen), configurador.Handler)
            break
        except OSError:
            if _painel_ja_ativo(chosen):
                url = f"http://127.0.0.1:{chosen}/"
                print(f"Painel ja ativo: {url}", flush=True)
                if open_browser:
                    threading.Thread(target=webbrowser.open, args=(url,),
                                     daemon=True).start()
                return
            chosen += 1
    if server is None:
        print(f"ERRO: nao foi possivel abrir o painel nas portas "
              f"{port}-{chosen - 1}.", file=sys.stderr, flush=True)
        return
    url = f"http://127.0.0.1:{chosen}/"
    print(f"Painel: {url}", flush=True)
    if open_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _version_key(path):
    """Extrai vX.Y do caminho para ordenar versoes do jogo corretamente."""
    match = re.search(r"v(\d+(?:\.\d+)+)", path)
    if match:
        return tuple(int(part) for part in match.group(1).split("."))
    return (0,)


def find_game_exe():
    explicit = os.environ.get("JADE_GAME_EXE", "")
    if explicit and os.path.isfile(explicit):
        return explicit
    if IS_WIN:
        return ""
    root = os.path.join(os.environ.get("WINEPREFIX", os.path.expanduser("~/.wine")),
                        "drive_c", "Project Jade", "Game")
    if not os.path.isdir(root):
        return ""
    found = []
    for cur, _, files in os.walk(root):
        if GAME_EXE_NAME in files:
            found.append(os.path.join(cur, GAME_EXE_NAME))
    if not found:
        return ""
    # Ordena por versao (v0.47 > v0.46), depois por data do arquivo.
    found.sort(key=lambda p: (_version_key(p), os.path.getmtime(p)))
    return found[-1]


def launch_game(base):
    exe = find_game_exe()
    if not exe:
        print(f"ERRO: nao achei '{GAME_EXE_NAME}'. Defina JADE_GAME_EXE=caminho/completo.",
              file=sys.stderr, flush=True)
        return None
    env = os.environ.copy()
    if IS_WIN:
        return subprocess.Popen([exe], cwd=os.path.dirname(exe), env=env)
    # O PyInstaller define LD_LIBRARY_PATH para o temp dele; isso pode quebrar
    # o Wine. O detector vai via LD_PRELOAD, que nao depende dessa variavel.
    env.pop("LD_LIBRARY_PATH", None)
    env["LD_PRELOAD"] = os.path.join(base, LIBNAME) + (
        ":" + env["LD_PRELOAD"] if env.get("LD_PRELOAD") else "")
    return subprocess.Popen(["wine", exe], cwd=os.path.dirname(exe), env=env)


_injected_pids = set()


def inject_game(base):
    import injetar_windows as inj
    dll = os.path.join(base, LIBNAME)
    pid, name = inj.find_game()
    if not pid:
        return False
    try:
        inj.inject(pid, dll)
        _injected_pids.add(pid)
        print(f"DLL injetada em {name} (pid {pid})", flush=True)
    except Exception as exc:
        print(f"falha ao injetar pid {pid}: {exc}", file=sys.stderr, flush=True)
        return False
    return True


def windows_watcher(base):
    """Reinjeta se o jogo for fechado e reaberto."""
    import injetar_windows as inj
    while True:
        time.sleep(5)
        try:
            pid, name = inj.find_game()
            if pid and pid not in _injected_pids:
                try:
                    inj.inject(pid, os.path.join(base, LIBNAME))
                    _injected_pids.add(pid)
                    print(f"DLL injetada em {name} (pid {pid})", flush=True)
                except Exception as exc:
                    print(f"falha ao injetar pid {pid}: {exc}",
                          file=sys.stderr, flush=True)
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser(
        description="Project Jade - mod de som (executavel unico)")
    ap.add_argument("--config", action="store_true",
                    help="abre somente o painel de configuracao")
    ap.add_argument("--inject", action="store_true",
                    help="Windows: injeta a DLL no jogo ja aberto")
    ap.add_argument("--no-game", action="store_true",
                    help="nao inicia o jogo")
    ap.add_argument("--no-panel", action="store_true",
                    help="nao abre o painel/navegador")
    ap.add_argument("--port", type=int, default=49778)
    args = ap.parse_args()

    base = ensure_assets()
    setup_env(base)

    if args.inject:
        if not IS_WIN:
            print("--inject so e usado no Windows.", file=sys.stderr)
            return 1
        return 0 if inject_game(base) else 1

    if args.config:
        run_panel(args.port, open_browser=True)
        return 0

    threading.Thread(target=run_daemon, name="jade-daemon", daemon=True).start()
    if not args.no_panel:
        threading.Thread(target=run_panel, args=(args.port, True),
                         name="jade-painel", daemon=True).start()
    if IS_WIN:
        threading.Thread(target=windows_watcher, args=(base,),
                         name="jade-injetor", daemon=True).start()

    proc = None
    if not args.no_game:
        proc = launch_game(base)
        if proc is None:
            return 1

    print("Mod ativo. Pressione Ctrl+C para sair.", flush=True)
    try:
        if proc is not None:
            proc.wait()
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
