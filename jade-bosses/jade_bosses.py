#!/usr/bin/env python3
"""Localizador de Boss/Elite do Project Jade MMO (Linux/Wine).

Comandos:
    python3 jade_bosses.py play [args do jogo]
        Abre o jogo com a sonda carregada (JADE_LD_PRELOAD) e o radar ligado.

    python3 jade_bosses.py start
        Liga apenas o radar (para um jogo que ja foi aberto com a sonda).

    python3 jade_bosses.py inject
        Tenta injetar a sonda no jogo ja aberto (gdb; exige ptrace liberado).

    python3 jade_bosses.py status
    python3 jade_bosses.py stop
    python3 jade_bosses.py build

O modo recomendado e `play`: feche o jogo atual e abra por aqui. A sonda so
pode entrar no processo no momento em que ele inicia (LD_PRELOAD) ou por
ptrace, que o sistema costuma bloquear (kernel.yama.ptrace_scope=1).
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
ROOT = os.path.join(HOME, ".jade-bosses")
STATE = os.environ.get("JADE_BOSS_STATE", os.path.join(ROOT, "state.txt"))
LOG = os.environ.get("JADE_BOSS_LOG", os.path.join(ROOT, "probe.log"))
PROBE_C = os.path.join(BASE, "jade_boss_probe.c")
PROBE_SO = os.path.join(BASE, "jade_boss_probe.so")
PROBE_DLL = os.path.join(BASE, "jade_boss_probe.dll")
RADAR = os.path.join(BASE, "jade_boss_radar.py")
INJECT = os.path.join(BASE, "injetar_linux.py")


def run(cmd, **kw):
    return subprocess.run(cmd, **kw)


def ensure_probe():
    if os.path.isfile(PROBE_SO) and os.path.getmtime(PROBE_SO) >= os.path.getmtime(PROBE_C):
        return PROBE_SO
    gcc = shutil.which("gcc") or shutil.which("clang")
    if not gcc:
        raise RuntimeError("gcc/clang nao encontrado para compilar a sonda")
    print("compilando sonda Linux...")
    res = run([gcc, "-shared", "-fPIC", "-O2", "-Wall",
               "-o", PROBE_SO, PROBE_C, "-ldl"])
    if res.returncode != 0:
        raise RuntimeError("falha ao compilar a sonda")
    return PROBE_SO


def start_radar():
    if not os.path.isfile(RADAR):
        raise RuntimeError("radar ausente: %s" % RADAR)
    res = run([sys.executable, RADAR, "start"])
    return res.returncode == 0


def find_game_pids():
    pids = []
    if not os.path.isdir("/proc"):
        return pids
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % entry, "r", encoding="utf-8",
                      errors="replace") as fh:
                comm = fh.read().strip()
        except OSError:
            continue
        if "Project Jade" in comm:
            pids.append(int(entry))
    return pids


def probe_loaded(pid):
    try:
        with open("/proc/%d/maps" % pid, "r", encoding="utf-8",
                  errors="replace") as fh:
            return "jade_boss_probe" in fh.read()
    except OSError:
        return False


def find_launcher():
    """Acha o AppImage/script que abre o jogo."""
    cands = []
    env = os.environ.get("JADE_LAUNCHER")
    if env:
        cands.append(env)
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        cands.append(appimage)
    cands.extend(sorted(glob.glob(os.path.join(
        HOME, "Downloads", "jade-linux", "appimage", "*.AppImage"))))
    cands.append(os.path.join(HOME, "Downloads", "jade-linux", "jade"))
    jade = shutil.which("jade")
    if jade:
        cands.append(jade)
    for path in cands:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def cmd_play(args):
    ensure_probe()
    os.makedirs(ROOT, exist_ok=True)
    start_radar()
    launcher = find_launcher()
    if not launcher:
        print("Nao encontrei o launcher do Project Jade (AppImage ou 'jade').")
        print("Defina JADE_LAUNCHER=/caminho/do/AppImage e tente de novo.")
        return 1
    env = os.environ.copy()
    env["JADE_LD_PRELOAD"] = PROBE_SO + (
        ":" + env["JADE_LD_PRELOAD"] if env.get("JADE_LD_PRELOAD") else "")
    env["JADE_BOSS_STATE"] = STATE
    env["JADE_BOSS_LOG"] = LOG
    os.makedirs(ROOT, exist_ok=True)
    print("Abrindo o jogo com a sonda de Boss/Elite...")
    print("  launcher: %s" % launcher)
    print("  sonda:    %s" % PROBE_SO)
    print("  estado:   %s" % STATE)
    sys.stdout.flush()
    try:
        os.execve(launcher, [launcher, "play"] + list(args), env)
    except OSError as exc:
        print("falha ao abrir o jogo: %s" % exc)
        return 1


def cmd_inject():
    pids = find_game_pids()
    if not pids:
        print("O jogo nao esta aberto. Use: python3 jade_bosses.py play")
        return 1
    if all(probe_loaded(p) for p in pids):
        print("Sonda ja carregada no jogo (pid %s)." %
              ", ".join(map(str, pids)))
        start_radar()
        return 0
    res = run([sys.executable, INJECT])
    return res.returncode


def cmd_status():
    res = run([sys.executable, RADAR, "status"])
    pids = find_game_pids()
    print("jogo: %s" % (", ".join("pid %d" % p for p in pids) or "fechado"))
    for p in pids:
        print("  sonda carregada: %s" % ("sim" if probe_loaded(p) else "nao"))
    try:
        if os.path.isfile(LOG):
            with open(LOG, "r", encoding="utf-8", errors="replace") as fh:
                tail = fh.read().splitlines()[-6:]
            if tail:
                print("probe.log:")
                for line in tail:
                    print("  " + line)
    except OSError:
        pass
    return res.returncode


def cmd_stop():
    return run([sys.executable, RADAR, "stop"]).returncode


def cmd_build():
    ensure_probe()
    print("sonda Linux: %s" % PROBE_SO)
    if os.path.isfile(PROBE_DLL):
        print("sonda Windows: %s (opcional)" % PROBE_DLL)
    return 0


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "play"
    rest = sys.argv[2:]
    try:
        if action == "play":
            return cmd_play(rest)
        if action in ("start", "on"):
            ensure_probe()
            os.makedirs(ROOT, exist_ok=True)
            start_radar()
            print("Radar ligado. Para a sonda entrar no jogo, abra-o com:")
            print("  python3 %s play" % os.path.basename(__file__))
            return 0
        if action == "inject":
            return cmd_inject()
        if action in ("status", "info"):
            return cmd_status()
        if action in ("stop", "off"):
            return cmd_stop()
        if action == "build":
            return cmd_build()
        print(__doc__)
        return 2
    except RuntimeError as exc:
        print("erro: %s" % exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
