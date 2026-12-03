#!/usr/bin/env python3
"""Injeta o localizador de Boss/Elite (jade_boss_probe.so) no jogo aberto.

Linux/Wine: usa gdb para chamar dlopen()/jade_boss_start() dentro do processo
do Project Jade. Nao requer reiniciar o jogo e nao altera arquivos do jogo.

Uso:
    python3 injetar_linux.py
    python3 injetar_linux.py --state /caminho/state.txt --pid 1234
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

GAME_COMM = "Project Jade"
PROBE_NAME = "jade_boss_probe.so"
DEFAULT_STATE = os.path.join(os.path.expanduser("~"), ".jade-bosses", "state.txt")


def list_game_pids():
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % entry, "r", encoding="utf-8",
                      errors="replace") as fh:
                comm = fh.read().strip()
        except OSError:
            continue
        if GAME_COMM in comm:
            pids.append(int(entry))
    return pids


def _maps(pid):
    try:
        with open("/proc/%d/maps" % pid, "r", encoding="utf-8",
                  errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def probe_loaded(pid, name=PROBE_NAME):
    return name in _maps(pid)


def game_ready(pid):
    return "GameAssembly.dll" in _maps(pid)


def state_fresh(state_path, seconds=5.0):
    try:
        return time.time() - os.path.getmtime(state_path) <= seconds
    except OSError:
        return False


def _gdb_str(value):
    return '"%s"' % str(value).replace("\\", "\\\\").replace('"', '\\"')


def inject(pid, lib_path, state_path):
    gdb = shutil.which("gdb")
    if not gdb:
        raise RuntimeError(
            "gdb nao encontrado. Instale o gdb para injetar no jogo aberto.")
    if not os.path.isfile(lib_path):
        raise RuntimeError("probe ausente: %s" % lib_path)
    if not game_ready(pid):
        raise RuntimeError("jogo ainda carregando (GameAssembly.dll ausente)")
    if probe_loaded(pid) and state_fresh(state_path):
        return True

    # O probe tambem possui um construtor para LD_PRELOAD. Aqui usamos
    # RTLD_LOCAL para nao interpor simbolos do jogo; o construtor inicia a
    # thread e jade_boss_start confirma/atualiza o caminho do estado.
    script = "\n".join([
        "set pagination off",
        "set confirm off",
        "set width 0",
        "set debuginfod enabled off",
        "handle SIGSEGV nostop noprint pass",
        "handle SIGBUS nostop noprint pass",
        "handle SIGILL nostop noprint pass",
        "handle SIGFPE nostop noprint pass",
        "handle SIGABRT nostop noprint pass",
        "handle SIGUSR1 nostop noprint pass",
        "handle SIGUSR2 nostop noprint pass",
        "handle SIGCHLD nostop noprint pass",
        "handle SIGALRM nostop noprint pass",
        "handle SIGIO nostop noprint pass",
        "handle SIGSYS nostop noprint pass",
        "handle SIGXCPU nostop noprint pass",
        "handle SIGXFSZ nostop noprint pass",
        "set $h = (void*)dlopen(%s, 0x2)" % _gdb_str(lib_path),
        "if $h == 0",
        '  printf "jade-boss-falha: dlopen\\n"',
        "else",
        "  set $f = (void*)dlsym($h, \"jade_boss_start\")",
        "  if $f == 0",
        '    printf "jade-boss-falha: simbolo jade_boss_start ausente\\n"',
        "  else",
        "    set $r = ((int(*)(const char*))$f)(%s)" % _gdb_str(state_path),
        '    printf "jade-boss-ret=%d\\n", $r',
        "  end",
        "end",
        "detach",
        "quit",
        "",
    ])
    fd, path = tempfile.mkstemp(prefix="jade-boss-inject-", suffix=".gdb")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(script)
        proc = subprocess.run(
            [gdb, "-q", "-p", str(pid), "-batch", "-x", path],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=90,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("gdb demorou demais para injetar (pid %d)" % pid)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

    output = proc.stdout or ""
    if "jade-boss-ret=1" not in output:
        detail = "\n".join(
            line for line in output.splitlines()
            if line.strip() and not line.startswith(("[New LWP", "Thread "))
        )[-800:]
        blocked = ("ptrace" in output.lower() or
                   "operation not permitted" in output.lower() or
                   "operação não permitida" in output.lower())
        hint = ""
        if blocked:
            hint = (
                "\n\nO sistema bloqueia anexar a processos existentes "
                "(kernel.yama.ptrace_scope).\n"
                "Use uma destas opcoes:\n"
                "  1) Feche o jogo e abra com:  ./jogar-com-bosses.sh\n"
                "     (a sonda entra por LD_PRELOAD, sem ptrace)\n"
                "  2) Libere o ptrace temporariamente e rode de novo:\n"
                "       sudo sysctl kernel.yama.ptrace_scope=0\n"
                "       python3 injetar_linux.py\n")
        raise RuntimeError("falha ao injetar (pid %d):\n%s%s" %
                           (pid, detail, hint))
    return True


def ensure_probe(pid=None, state_path=None, lib_path=None):
    state_path = state_path or DEFAULT_STATE
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    lib_path = lib_path or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), PROBE_NAME)
    targets = [pid] if pid else list_game_pids()
    if not targets:
        raise RuntimeError("jogo nao encontrado (abra o Project Jade e tente de novo)")
    for target in targets:
        inject(target, lib_path, state_path)
    return targets


def main():
    ap = argparse.ArgumentParser(description="Injeta o localizador de Boss/Elite")
    ap.add_argument("--lib", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), PROBE_NAME))
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--pid", type=int, default=0)
    args = ap.parse_args()
    try:
        pids = ensure_probe(args.pid, args.state, args.lib)
    except RuntimeError as exc:
        print(str(exc))
        return 1
    print("probe iniciado no(s) pid(s): %s" % ", ".join(map(str, pids)))
    print("estado: %s" % args.state)
    time.sleep(1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
