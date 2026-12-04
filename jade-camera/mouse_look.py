#!/usr/bin/env python3
"""Mouse look horizontal (100% local, XInput2 -> arquivo compartilhado).

Le os deltas brutos do mouse (XI2 RawMotion) e escreve em
jade_mouse_yaw.bin apenas os 2 floats s,c (sen/cos do meio-angle do yaw).
O code cave da DLL le esses valores a cada frame. Se o arquivo falhar,
usa os valores fixos de jade_camera.py.
"""

from __future__ import annotations

import math
import os
import select
import signal
import struct
import sys
import time

from Xlib import display
from Xlib.ext import xinput

ROOT = os.path.join(os.path.expanduser("~"), ".jade-camera")
PID_FILE = os.path.join(ROOT, "mouse_look.pid")
LOG_FILE = os.path.join(ROOT, "mouse_look.log")

SENSITIVITY = 0.12   # graus por contagem bruta do mouse
BASE_YAW = 0.0       # mesmo YAW_DEG de jade_camera.py
WRITE_INTERVAL = 1.0 / 30.0
XI_RAWMOTION = 17
XI_RAWBUTTONPRESS = 15
XI_RAWBUTTONRELEASE = 16

def _yaw_path():
    env = os.environ.get("JADE_MOUSE_YAW")
    if env:
        return env
    # tenta achar o yaw ao lado do jogo (v0.51+), senão usa o mais recente
    home = os.path.expanduser("~")
    roots = [os.path.join(home, ".wine", "drive_c", "Project Jade", "Game")]
    candidates = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for cur, _dirs, files in os.walk(root):
            if "jade_mouse_yaw.bin" in files:
                candidates.append(os.path.join(cur, "jade_mouse_yaw.bin"))
    if candidates:
        candidates.sort(key=lambda p: os.path.getmtime(p))
        return candidates[-1]
    # fallback: ao lado do exe mais novo
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for cur, _dirs, files in os.walk(root):
            if "Project Jade MMO.exe" in files:
                found.append(os.path.join(cur, "jade_mouse_yaw.bin"))
    if found:
        found.sort()
        return found[-1]
    return os.path.join(home, ".wine/drive_c/Project Jade/Game/jade_mouse_yaw.bin")

YAW_PATH = _yaw_path()

def require_middle_button():
    e = os.environ.get("JADE_MOUSE_REQUIRE_MIDDLE", "1").strip().lower()
    return e not in ("0", "false", "no")


def log(msg):
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write("%s\n" % msg)


def read_file():
    try:
        with open(YAW_PATH, "rb") as fh:
            data = fh.read(8)
        if len(data) < 8:
            raise ValueError("arquivo com menos de 8 bytes")
        return struct.unpack("<2f", data)
    except (OSError, ValueError, struct.error):
        half = math.radians(BASE_YAW) * 0.5
        return math.sin(half), math.cos(half)


def write_values(degrees):
    """Sobrescreve os 8 bytes no mesmo arquivo (o DLL mantem o handle aberto)."""
    half = math.radians(degrees) * 0.5
    data = struct.pack("<2f", math.sin(half), math.cos(half))
    try:
        with open(YAW_PATH, "r+b", buffering=0) as fh:
            fh.seek(0)
            fh.write(data)
    except OSError:
        with open(YAW_PATH, "wb", buffering=0) as fh:
            fh.write(data)


def read_yaw():
    s, c = read_file()
    return math.degrees(2.0 * math.atan2(s, c))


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
    focus = dpy.get_input_focus().focus
    name = ""
    try:
        if focus is not None and focus != dpy.screen().root:
            name = focus.get_wm_name() or ""
    except Exception:
        name = ""
    if name:
        return "Project Jade" in name
    return game_window_exists(dpy)


def fp3232(data, off):
    """XI2 envia valuators como fixed-point 32.32, nao como double."""
    integral, frac = struct.unpack_from("<iI", data, off)
    return integral + frac / 4294967296.0


def parse_raw(data):
    """Extrai (dx, dy) de um XIRawEvent."""
    try:
        _dev, _time, _detail, _src, vlen, _flags, _pad = struct.unpack_from(
            "<HIIHHII", data, 0)
        mask = data[22:22 + vlen * 4]
        start = 22 + vlen * 4
        vals = []
        for byte in mask:
            for bit in range(8):
                if byte & (1 << bit):
                    vals.append(fp3232(data, start))
                    start += 8
        dx = vals[0] if len(vals) > 0 else 0.0
        dy = vals[1] if len(vals) > 1 else 0.0
        return dx, dy
    except (struct.error, IndexError):
        return 0.0, 0.0


def run():
    dpy = display.Display()
    dpy.xinput_query_version()
    root = dpy.screen().root
    mask = xinput.RawMotionMask
    # botão do meio (scroll) para girar câmera ao redor do player
    for name in ("RawButtonPressMask", "RawButtonReleaseMask"):
        mask |= getattr(xinput, name, 0)
    root.xinput_select_events([(xinput.AllDevices, mask)])
    dpy.sync()

    need_middle = require_middle_button()
    middle_held = False
    yaw = read_yaw()
    last_write = 0.0
    last_focus_check = 0.0
    focused = False
    log("iniciado: sens=%.3f yaw=%.2f middle_hold=%s yaw_path=%s" % (SENSITIVITY, yaw, need_middle, YAW_PATH))
    write_values(yaw)

    while True:
        now = time.monotonic()
        if now - last_focus_check >= 0.25:
            new_focused = game_focused(dpy)
            if new_focused != focused:
                log("focus=%s" % new_focused)
            focused = new_focused
            last_focus_check = now
            if not focused:
                middle_held = False

        ready, _, _ = select.select([dpy.fileno()], [], [], 0.02)
        if not ready:
            continue
        while dpy.pending_events():
            event = dpy.next_event()
            etype = getattr(event, "type", 0)
            if etype != 35:
                continue
            evtype = getattr(event, "evtype", 0)

            if evtype in (XI_RAWBUTTONPRESS, XI_RAWBUTTONRELEASE):
                # RawEvent: <HIIHHII ...> => detail é o 3º campo (uint32)
                detail = None
                try:
                    detail = struct.unpack_from("<HIIHHII", event.data, 0)[2]
                except Exception:
                    detail = getattr(event, "detail", None)
                if detail == 2:
                    middle_held = bool(focused) if evtype == XI_RAWBUTTONPRESS else False
                    log("middle_button=%s held=%s focused=%s" % ("down" if evtype == XI_RAWBUTTONPRESS else "up", middle_held, focused))
                continue

            if not focused:
                continue

            if evtype == XI_RAWMOTION:
                if need_middle and not middle_held:
                    continue
                dx, _dy = parse_raw(event.data)
                if not dx:
                    continue
                yaw += dx * SENSITIVITY
                if now - last_write >= WRITE_INTERVAL:
                    write_values(yaw)
                    last_write = now
                    log("dx=%.1f yaw=%.2f middle=%s" % (dx, yaw, middle_held))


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
        print("Mouse look ja em execucao (pid %d)." % pid())
        return 0
    os.makedirs(ROOT, exist_ok=True)
    write_values(read_yaw())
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
    print("Mouse look iniciado (pid %d)." % child)
    return 0


def stop():
    p = pid()
    if not alive(p):
        print("Mouse look nao estava em execucao.")
    else:
        try:
            os.kill(p, signal.SIGTERM)
            print("Mouse look encerrado (pid %d)." % p)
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
        print("Mouse look: %s (yaw=%.2f)" %
              ("ativo (pid %d)" % pid() if alive(pid()) else "parado",
               read_yaw()))
        return 0
    if cmd == "set" and len(sys.argv) > 2:
        try:
            deg = float(sys.argv[2])
        except ValueError:
            print("Uso: mouse_look.py set GRAUS")
            return 2
        write_values(deg)
        print("Yaw definido para %.2f graus." % deg)
        return 0
    print("Uso: mouse_look.py [start|stop|status|set GRAUS]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
