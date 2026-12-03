#!/usr/bin/env python3
"""Setas -> WASD para o Project Jade (100% local, via X11/XTest).

Le o estado das setas com XQueryKeymap e sintetiza W/A/S/D com XTest somente
enquanto a janela do jogo estiver ativa. Nenhum arquivo do jogo e alterado.
"""

from __future__ import annotations

import os
import signal
import sys
import time

from Xlib import X, XK, display
from Xlib.ext import xtest

PID_FILE = os.path.join(os.path.expanduser("~"), ".jade-camera", "key_remap.pid")
LOG_FILE = os.path.join(os.path.expanduser("~"), ".jade-camera", "key_remap.log")

# seta -> letra que o jogo espera
MAP = (
    (XK.XK_Up, XK.XK_W),
    (XK.XK_Left, XK.XK_A),
    (XK.XK_Down, XK.XK_S),
    (XK.XK_Right, XK.XK_D),
)


def game_window_exists(dpy):
    root = dpy.screen().root
    for win in root.query_tree().children:
        try:
            name = win.get_wm_name() or ""
        except Exception:
            continue
        if "Project Jade" in name:
            return True
    return False


def game_focused(dpy):
    """O Wine usa uma janela de foco sem nome; nela, confere se o jogo existe."""
    focus = dpy.get_input_focus().focus
    name = ""
    try:
        if focus is not None and focus != dpy.screen().root:
            name = focus.get_wm_name() or ""
    except Exception:
        name = ""
    if name:
        return "Project Jade" in name
    # Janela de foco sem titulo (tipica do Wine): assume que e o jogo se a
    # janela titulada "Project Jade MMO" estiver mapeada.
    return game_window_exists(dpy)


def key_down(keymap, keycode):
    return bool(keymap[keycode // 8] & (1 << (keycode % 8)))


def run():
    dpy = display.Display()

    pairs = []
    for src, dst in MAP:
        kc_src = dpy.keysym_to_keycode(src)
        kc_dst = dpy.keysym_to_keycode(dst)
        if kc_src and kc_dst:
            pairs.append((kc_src, kc_dst))
    if not pairs:
        raise RuntimeError("nao foi possivel resolver os keycodes das setas/WASD")

    prev = {kc_src: False for kc_src, _ in pairs}
    held = set()          # keycodes WASD sintetizados atualmente pressionados
    focused = False
    next_check = 0.0

    while True:
        now = time.monotonic()
        if now >= next_check:
            focused = game_focused(dpy)
            next_check = now + 0.25

        if not focused and held:
            for kc in list(held):
                xtest.fake_input(dpy, X.KeyRelease, kc)
                dpy.sync()
            held.clear()

        keymap = dpy.query_keymap()
        for kc_src, kc_dst in pairs:
            down = key_down(keymap, kc_src)
            was_down = prev[kc_src]
            prev[kc_src] = down
            if down == was_down or not focused:
                continue
            if down:
                xtest.fake_input(dpy, X.KeyPress, kc_dst)
                held.add(kc_dst)
                action = "down"
            else:
                xtest.fake_input(dpy, X.KeyRelease, kc_dst)
                held.discard(kc_dst)
                action = "up"
            dpy.sync()
            print("seta %d -> WASD %d (%s)" % (kc_src, kc_dst, action),
                  flush=True)
        time.sleep(0.01)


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


def start():
    if alive(pid()):
        print("Remap ja em execucao (pid %d)." % pid())
        return 0
    os.makedirs(os.path.dirname(PID_FILE), exist_ok=True)
    log = open(LOG_FILE, "ab", buffering=0)
    child = os.fork()
    if child == 0:
        os.setsid()
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        try:
            run()
        except Exception as exc:
            print("ERRO: %s: %s" % (type(exc).__name__, exc), flush=True)
        os._exit(1)
    log.close()
    with open(PID_FILE, "w", encoding="ascii") as fh:
        fh.write("%d\n" % child)
    print("Remap iniciado (pid %d): setas -> WASD." % child)
    return 0


def stop():
    p = pid()
    if not alive(p):
        print("Remap nao estava em execucao.")
    else:
        try:
            os.kill(p, signal.SIGTERM)
            print("Remap encerrado (pid %d)." % p)
        except OSError as exc:
            print("ERRO ao encerrar: %s" % exc)
    try:
        os.unlink(PID_FILE)
    except OSError:
        pass
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "start"
    if cmd in ("start", "--start"):
        return start()
    if cmd in ("stop", "--stop"):
        return stop()
    if cmd in ("status", "--status"):
        print("Remap: %s" % ("ativo (pid %d)" % pid() if alive(pid()) else "parado"))
        return 0
    print("Uso: key_remap.py [start|stop|status]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
