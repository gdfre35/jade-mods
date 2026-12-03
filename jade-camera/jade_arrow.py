#!/usr/bin/env python3
"""Ferramenta separada da seta do Project Jade (Linux/X11).

Controla o overlay `arrow_overlay.py` e registra uma tecla global que liga e
desliga a seta. Nao patcha DLL/cenas, nao mexe no servidor e nao depende do
modo camera.

Uso:
    python3 jade_arrow.py start     # inicia a ferramenta (e a seta, se estiver parada)
    python3 jade_arrow.py stop      # encerra a ferramenta e a seta
    python3 jade_arrow.py status    # mostra o estado
    python3 jade_arrow.py toggle    # alterna a seta sem usar a tecla

Tecla padrao: F9. Para usar outra, defina JADE_ARROW_TOGGLE antes de iniciar:

    JADE_ARROW_TOGGLE=F10 python3 jade_arrow.py start
"""

from __future__ import annotations

import os
import signal
import sys
import time

from Xlib import XK, display

import arrow_overlay

ROOT = os.path.join(os.path.expanduser("~"), ".jade-camera")
PID_FILE = os.path.join(ROOT, "jade_arrow.pid")
LOG_FILE = os.path.join(ROOT, "jade_arrow.log")

# Tecla de ligar/desligar. XK.XK_<nome> (ex.: F9, F10, Insert, Home).
KEY_NAME = os.environ.get("JADE_ARROW_TOGGLE", "F9").upper()
KEY_SYM = getattr(XK, "XK_" + KEY_NAME, XK.XK_F9)


def log(msg):
    os.makedirs(ROOT, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write("%s\n" % msg)


def pid():
    try:
        with open(PID_FILE, "r", encoding="ascii") as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return 0


def alive(p):
    if not p:
        return False
    try:
        os.kill(p, 0)
        return True
    except OSError:
        return False


def toggle():
    """Liga a seta se estiver parada; desliga se estiver ativa."""
    p = arrow_overlay.pid()
    if arrow_overlay.alive(p):
        arrow_overlay.stop()
        log("seta DESLIGADA (%s)" % KEY_NAME)
    else:
        arrow_overlay.start()
        log("seta LIGADA (%s)" % KEY_NAME)


def run():
    dpy = display.Display()
    keycode = dpy.keysym_to_keycode(KEY_SYM)
    if not keycode:
        raise RuntimeError("tecla %s nao existe neste teclado" % KEY_NAME)
    byte = keycode // 8
    bit = 1 << (keycode % 8)

    log("ferramenta iniciada: tecla=%s keycode=%d" % (KEY_NAME, keycode))
    was_down = False
    while True:
        keymap = dpy.query_keymap()
        down = bool(keymap[byte] & bit)
        if down and not was_down:
            try:
                toggle()
            except Exception as exc:
                log("ERRO ao alternar: %s: %s" % (type(exc).__name__, exc))
        was_down = down
        time.sleep(0.01)


def start():
    if alive(pid()):
        print("Ferramenta ja em execucao (pid %d)." % pid())
        return 0
    os.makedirs(ROOT, exist_ok=True)
    logf = open(LOG_FILE, "ab", buffering=0)
    child = os.fork()
    if child == 0:
        os.setsid()
        os.dup2(logf.fileno(), 1)
        os.dup2(logf.fileno(), 2)
        try:
            run()
        except Exception as exc:
            print("ERRO: %s: %s" % (type(exc).__name__, exc), flush=True)
        os._exit(1)
    logf.close()
    with open(PID_FILE, "w", encoding="ascii") as fh:
        fh.write("%d\n" % child)
    print("Ferramenta iniciada (pid %d): %s liga/desliga a seta." %
          (child, KEY_NAME))
    if not arrow_overlay.alive(arrow_overlay.pid()):
        arrow_overlay.start()
    return 0


def stop():
    p = pid()
    if alive(p):
        try:
            os.kill(p, signal.SIGTERM)
            print("Ferramenta encerrada (pid %d)." % p)
        except OSError as exc:
            print("ERRO ao encerrar: %s" % exc)
    else:
        print("Ferramenta nao estava em execucao.")
    # A ferramenta e a dona da seta: ao sair, desliga o overlay tambem.
    arrow_overlay.stop()
    try:
        os.unlink(PID_FILE)
    except OSError:
        pass
    return 0


def status():
    p = pid()
    print("Ferramenta: %s" %
          ("ativa (pid %d)" % p if alive(p) else "parada"))
    print("Tecla: %s" % KEY_NAME)
    arrow_overlay.status()
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "start"
    if cmd in ("start", "--start"):
        return start()
    if cmd in ("stop", "--stop"):
        return stop()
    if cmd in ("status", "--status"):
        return status()
    if cmd in ("toggle", "--toggle"):
        toggle()
        return 0
    print("Uso: jade_arrow.py [start|stop|status|toggle]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
