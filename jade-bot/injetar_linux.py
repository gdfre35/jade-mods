#!/usr/bin/env python3
"""Injeta o detector do jade-bot em um jogo Wine/Proton ja aberto (Linux).

O bot normalmente inicia o jogo por conta propria com LD_PRELOAD. Quando o
jogo foi aberto pela Steam (Proton/pressure-vessel), o LD_PRELOAD do host nao
chega ao processo, entao este modulo carrega o detector com o gdb e chama a
funcao `jade_bot_start` exportada por ele.

O gdb e usado porque ja sabe chamar dlopen()/dlsym() dentro de um processo
multithread parado; nao instalamos nada. Requer o pacote `gdb` no sistema.
"""

import os
import shutil
import subprocess
import tempfile
import time

GAME_COMM = "Project Jade"
PROBE_NAME = "jade_bot_probe.so"


def list_game_pids():
    """PIDs cujo /proc/<pid>/comm e o do Project Jade (Wine ou Proton)."""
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
    """True quando o IL2CPP do jogo ja esta carregado (evita injetar cedo)."""
    return "GameAssembly.dll" in _maps(pid)


def state_fresh(state_path, seconds=5.0):
    """True se o detector ja esta publicando estado agora."""
    try:
        return time.time() - os.path.getmtime(state_path) <= seconds
    except OSError:
        return False


def gdb_available():
    return shutil.which("gdb") is not None


def _gdb_str(value):
    return '"%s"' % str(value).replace("\\", "\\\\").replace('"', '\\"')


def inject(pid, lib_path, state_path):
    """Carrega `lib_path` no processo `pid` e inicia o detector.

    Retorna True se o detector foi iniciado. Levanta RuntimeError com uma
    mensagem util quando o gdb nao existe ou a injecao falha.
    """
    gdb = shutil.which("gdb")
    if not gdb:
        raise RuntimeError(
            "gdb nao encontrado. Instale 'gdb' (ex.: sudo pacman -S gdb) "
            "para injetar o detector no jogo da Steam/Proton.")
    if not os.path.isfile(lib_path):
        raise RuntimeError("detector ausente: %s" % lib_path)
    if not game_ready(pid):
        raise RuntimeError("jogo ainda carregando (GameAssembly.dll ausente)")
    # Ja foi iniciado por LD_PRELOAD (ex.: opcoes de inicializacao da Steam).
    if probe_loaded(pid) and state_fresh(state_path):
        return True

    script = "\n".join([
        "set pagination off",
        "set confirm off",
        "set width 0",
        "set debuginfod enabled off",
        # Wine usa varios sinais internamente (excecoes, suspender threads).
        # Sem isto, um sinal durante uma chamada do gdb aborta a injecao.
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
        # RTLD_LOCAL: o simbolo clock_gettime do probe nao interpoe o do jogo.
        # Assim o worker so nasce quando chamamos jade_bot_start().
        "set $h = (void*)dlopen(%s, 0x2)" % _gdb_str(lib_path),
        "if $h == 0",
        '  printf "jade-bot-falha: dlopen\\n"',
        "else",
        "  set $f = (void*)dlsym($h, \"jade_bot_start\")",
        "  if $f == 0",
        '    printf "jade-bot-falha: simbolo jade_bot_start ausente\\n"',
        "  else",
        "    set $r = ((int(*)(const char*))$f)(%s)" % _gdb_str(state_path),
        '    printf "jade-bot-ret=%d\\n", $r',
        "  end",
        "end",
        "detach",
        "quit",
        "",
    ])
    fd, path = tempfile.mkstemp(prefix="jade-bot-inject-", suffix=".gdb")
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
    if "jade-bot-ret=1" not in output:
        detail = "\n".join(
            line for line in output.splitlines()
            if line.strip() and not line.startswith(("[New LWP", "Thread "))
        )[-600:]
        raise RuntimeError("falha ao injetar (pid %d):\n%s" % (pid, detail))
    return True


if __name__ == "__main__":
    import argparse
    import sys
    import time

    ap = argparse.ArgumentParser(description="Injeta o detector do jade-bot")
    ap.add_argument("--lib", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), PROBE_NAME))
    ap.add_argument("--state", default=os.path.join(
        os.path.expanduser("~"), ".jade-bot", "bot_state.txt"))
    ap.add_argument("--pid", type=int, default=0)
    args = ap.parse_args()

    targets = [args.pid] if args.pid else list_game_pids()
    if not targets:
        print("jogo nao encontrado (abra o Project Jade e tente de novo)")
        sys.exit(1)
    for pid in targets:
        try:
            inject(pid, args.lib, args.state)
            print("detector iniciado no pid %d" % pid)
        except RuntimeError as exc:
            print(str(exc))
            sys.exit(1)
    print("estado: %s" % args.state)
    time.sleep(1)
