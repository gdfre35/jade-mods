#!/usr/bin/env python3
"""Contador de FPS sempre ativo, separado da seta (Linux/X11).

Le `UnityEngine.Time.frameCount` que o detector do jade-bot ja publica no
state, calcula FPS = diferenca de frames / diferenca de tempo, e desenha
`NN FPS` no canto superior direito da janela do jogo. Nao ha hook extra no
jogo. Fica sempre ativo quando a janela do jogo aparece; a janela de FPS e
filha da janela do jogo, sem fundo, com shape vazio de input (cliques
passam atraves).

Uso:
    python3 jade_fps.py start          # inicia o contador
    python3 jade_fps.py stop           # encerra
    python3 jade_fps.py status         # estado
    python3 jade_fps.py enable-autostart   # inicia sempre que o jogo abrir

Sem programa separado da seta: `jade_arrow.py` nao desenha nem controla FPS.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import signal
import sys
import time

ROOT = os.path.join(os.path.expanduser("~"), ".jade-camera")
PID_FILE = os.path.join(ROOT, "jade_fps.pid")
LOG_FILE = os.path.join(ROOT, "jade_fps.log")
AUTOSTART_DIR = os.path.join(os.path.expanduser("~"), ".config", "autostart")
AUTOSTART_FILE = os.path.join(AUTOSTART_DIR, "jade-fps.desktop")

# Espelho para status/ferramentas externas. O desenho no jogo nao depende dele.
FPS_FILE = "/tmp/jade-game-fps.txt"

# State do jade-bot (o mais recente dos caminhos possiveis e usado).
STATE_ENV = "JADE_SOUND_BOT_STATE"
BOT_STATE = os.path.join(os.path.expanduser("~"), ".jade-bot", "bot_state.txt")
EXTRA_STATES = ("/tmp/jade-bot-state.txt",)
MAX_STATE_AGE = 2.5

# Janela de FPS no canto superior direito.
WIN_W = 100
WIN_H = 28
MARGIN = 12
TEXT_X = 8
TEXT_Y = 18
FPS = 10

FPS_SMOOTH = 0.35
FPS_MIN = 1.0
FPS_MAX = 240.0

# Fonte: tenta negrito 14px; `fixed` e o fallback universal do X11.
FONT_NAME = b"-misc-fixed-bold-r-normal--14-*-*-*-c-*-iso8859-1"
FALLBACK_FONT = b"fixed"

# ---- X11 ------------------------------------------------------------------
class XSetWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("background_pixmap", ctypes.c_ulong),
        ("background_pixel", ctypes.c_ulong),
        ("border_pixmap", ctypes.c_ulong),
        ("border_pixel", ctypes.c_ulong),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("cursor", ctypes.c_ulong),
    ]


class XClassHint(ctypes.Structure):
    _fields_ = [("res_name", ctypes.c_void_p), ("res_class", ctypes.c_void_p)]


XErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_x_error_handler = XErrorHandler(lambda dpy, event: 0)


def setup_x11(lib):
    lib.XSetErrorHandler.argtypes = [XErrorHandler]
    lib.XSetErrorHandler(_x_error_handler)
    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.restype = ctypes.c_ulong
    lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
    lib.XDefaultScreen.restype = ctypes.c_int
    lib.XWhitePixel.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XWhitePixel.restype = ctypes.c_ulong
    lib.XBlackPixel.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XBlackPixel.restype = ctypes.c_ulong
    lib.XCreateWindow.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
        ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_int,
        ctypes.c_uint, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
    lib.XCreateWindow.restype = ctypes.c_ulong
    lib.XMapRaised.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XUnmapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XClearWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XCreateGC.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    lib.XCreateGC.restype = ctypes.c_void_p
    lib.XSetForeground.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    lib.XFillRectangle.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
    lib.XLoadQueryFont.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.XLoadQueryFont.restype = ctypes.c_void_p
    lib.XFreeFont.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.XDrawString.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    lib.XFlush.argtypes = [ctypes.c_void_p]
    lib.XFreeGC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XCreatePixmap.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_uint, ctypes.c_uint,
        ctypes.c_uint]
    lib.XCreatePixmap.restype = ctypes.c_ulong
    lib.XFreePixmap.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XQueryTree.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
        ctypes.POINTER(ctypes.c_uint)]
    lib.XQueryTree.restype = ctypes.c_int
    lib.XGetClassHint.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(XClassHint)]
    lib.XGetClassHint.restype = ctypes.c_int
    lib.XGetGeometry.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
    lib.XGetGeometry.restype = ctypes.c_int
    lib.XFree.argtypes = [ctypes.c_void_p]
    lib.XCloseDisplay.argtypes = [ctypes.c_void_p]


def find_game_window(lib, dpy):
    """Devolve (id, largura, altura) da janela X11 do jogo, ou None."""
    root = lib.XDefaultRootWindow(dpy)
    children = ctypes.POINTER(ctypes.c_ulong)()
    parent = ctypes.c_ulong()
    tree_root = ctypes.c_ulong()
    n = ctypes.c_uint()
    if not lib.XQueryTree(dpy, root, ctypes.byref(tree_root),
                          ctypes.byref(parent), ctypes.byref(children),
                          ctypes.byref(n)):
        return None
    best = None
    try:
        for i in range(n.value):
            wid = children[i]
            hint = XClassHint()
            if lib.XGetClassHint(dpy, wid, ctypes.byref(hint)):
                name = ctypes.string_at(hint.res_name).lower() \
                    if hint.res_name else b""
                cls = ctypes.string_at(hint.res_class).lower() \
                    if hint.res_class else b""
                if hint.res_name:
                    lib.XFree(hint.res_name)
                if hint.res_class:
                    lib.XFree(hint.res_class)
                if b"project jade mmo" not in name and \
                        b"project jade mmo" not in cls:
                    continue
                r = ctypes.c_ulong()
                x = ctypes.c_int()
                y = ctypes.c_int()
                w = ctypes.c_uint()
                h = ctypes.c_uint()
                bw = ctypes.c_uint()
                depth = ctypes.c_uint()
                if not lib.XGetGeometry(dpy, wid, ctypes.byref(r),
                                        ctypes.byref(x), ctypes.byref(y),
                                        ctypes.byref(w), ctypes.byref(h),
                                        ctypes.byref(bw), ctypes.byref(depth)):
                    continue
                if w.value >= 400 and h.value >= 300:
                    area = w.value * h.value
                    if best is None or area > best[1] * best[2]:
                        best = (wid, w.value, h.value)
    finally:
        if children:
            lib.XFree(children)
    return best


# ---- FPS ------------------------------------------------------------------
def read_state(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            parts = fh.read().split()
    except OSError:
        return {}
    out = {}
    for part in parts:
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        try:
            out[key] = float(value)
        except ValueError:
            out[key] = value
    return out


def state_path():
    candidates = [os.environ.get(STATE_ENV)]
    candidates.append(BOT_STATE)
    candidates.extend(EXTRA_STATES)
    best = ("", -1.0)
    for path in candidates:
        if not path:
            continue
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if mtime > best[1]:
            best = (path, mtime)
    return best


def fps_from_state(st, ctx):
    """Calcula FPS com fc/t do state do detector; ctx guarda amostra anterior."""
    if not st:
        return ctx.get("fps")
    try:
        fc = float(st["fc"])
        t = float(st["t"])
    except (KeyError, TypeError, ValueError):
        return ctx.get("fps")
    if fc < 0:
        return ctx.get("fps")
    last_fc, last_t = ctx.get("fc"), ctx.get("t")
    ctx["fc"], ctx["t"] = fc, t
    if last_fc is None or last_t is None or t <= last_t or fc < last_fc:
        return ctx.get("fps")
    dt = (t - last_t) / 1000.0
    if dt <= 0 or dt > 2.0:
        return ctx.get("fps")
    value = (fc - last_fc) / dt
    if value < FPS_MIN or value > FPS_MAX:
        return ctx.get("fps")
    old = ctx.get("fps")
    ctx["fps"] = value if old is None else old + FPS_SMOOTH * (value - old)
    return ctx["fps"]


def write_fps(value):
    try:
        with open(FPS_FILE, "w", encoding="ascii") as fh:
            fh.write("fps=%d\n" % int(value))
    except OSError:
        pass


def read_fps():
    try:
        with open(FPS_FILE, "r", encoding="ascii") as fh:
            value = fh.readline().strip()
        if value.startswith("fps="):
            return int(value[4:])
    except (OSError, ValueError):
        pass
    return None


# ---- Overlay ---------------------------------------------------------------
class FpsWindow:
    def __init__(self, dpy, lib, xext, shape_ok, black, white, parent, pw, ph):
        self.dpy = dpy
        self.lib = lib
        self.xext = xext
        self.shape_ok = shape_ok
        self.white = white
        self.black = black
        self.win = 0
        self.mask = 0
        self.mask_gc = 0
        self.gc = 0
        self.font = 0
        self.mapped = False
        self.last_text = None

        attrs = XSetWindowAttributes()
        attrs.background_pixmap = 0
        attrs.border_pixel = 0
        attrs.override_redirect = 1
        xpos = max(0, pw - WIN_W - MARGIN)
        ypos = max(0, MARGIN)
        self.win = lib.XCreateWindow(
            dpy, parent, xpos, ypos, WIN_W, WIN_H, 0, 0, 1, None,
            0x0001 | 0x0008 | 0x0200, ctypes.byref(attrs))  # BackPixmap/Border/Override
        if not self.win:
            return
        if shape_ok:
            # Cliques passam atraves.
            xext.XShapeCombineRectangles(
                dpy, self.win, 2, 0, 0, None, 0, 0, 0)  # ShapeInput / Set
        self.mask = lib.XCreatePixmap(dpy, self.win, WIN_W, WIN_H, 1)
        if self.mask:
            self.mask_gc = lib.XCreateGC(dpy, self.mask, 0, None)
        self.gc = lib.XCreateGC(dpy, self.win, 0, None)
        self.font = lib.XLoadQueryFont(dpy, FONT_NAME)
        if not self.font:
            self.font = lib.XLoadQueryFont(dpy, FALLBACK_FONT)

    def draw(self, text):
        if not self.win:
            return
        data = text.encode("ascii", errors="replace")
        if self.mask and self.mask_gc:
            self.lib.XSetForeground(self.dpy, self.mask_gc, 0)
            self.lib.XFillRectangle(self.dpy, self.mask, self.mask_gc,
                                    0, 0, WIN_W, WIN_H)
            if self.font:
                self.lib.XSetForeground(self.dpy, self.mask_gc, 1)
                self.lib.XDrawString(self.dpy, self.mask, self.mask_gc,
                                     TEXT_X, TEXT_Y, data, len(data))
            if self.shape_ok:
                self.xext.XShapeCombineMask(
                    self.dpy, self.win, 0, 0, 0, self.mask, 0, 0)  # ShapeBounding / Set
        if self.gc:
            if self.shape_ok:
                self.lib.XSetForeground(self.dpy, self.gc, self.black)
                self.lib.XFillRectangle(self.dpy, self.win, self.gc,
                                        0, 0, WIN_W, WIN_H)
            else:
                self.lib.XClearWindow(self.dpy, self.win)
            if self.font:
                self.lib.XSetForeground(self.dpy, self.gc, self.white)
                self.lib.XDrawString(self.dpy, self.win, self.gc,
                                     TEXT_X, TEXT_Y, data, len(data))
        self.lib.XFlush(self.dpy)

    def map(self):
        if self.win and not self.mapped:
            self.lib.XMapRaised(self.dpy, self.win)
            self.mapped = True
        elif self.win:
            self.lib.XRaiseWindow(self.dpy, self.win)

    def destroy(self):
        if self.mapped:
            self.lib.XUnmapWindow(self.dpy, self.win)
            self.mapped = False
        if self.mask_gc:
            self.lib.XFreeGC(self.dpy, self.mask_gc)
            self.mask_gc = 0
        if self.mask:
            self.lib.XFreePixmap(self.dpy, self.mask)
            self.mask = 0
        if self.gc:
            self.lib.XFreeGC(self.dpy, self.gc)
            self.gc = 0
        if self.font:
            self.lib.XFreeFont(self.dpy, self.font)
            self.font = 0
        if self.win:
            self.lib.XDestroyWindow(self.dpy, self.win)
            self.win = 0
        if self.dpy:
            self.lib.XFlush(self.dpy)


# ---- processo --------------------------------------------------------------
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


def run():
    if sys.platform == "win32":
        raise RuntimeError("contador de FPS e exclusivo da versao Linux/X11")

    lib = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
    setup_x11(lib)
    dpy = lib.XOpenDisplay(None)
    if not dpy:
        raise RuntimeError("nao foi possivel abrir o display X11")

    shape_ok = False
    xext = None
    try:
        xext = ctypes.CDLL("libXext.so.6")
        xext.XShapeCombineRectangles.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
            ctypes.c_int]
        xext.XShapeCombineMask.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
        shape_ok = True
    except Exception:
        xext = None

    screen = lib.XDefaultScreen(dpy)
    black = lib.XBlackPixel(dpy, screen)
    white = lib.XWhitePixel(dpy, screen)

    overlay = None
    game = None
    game_id = 0
    last_game_scan = 0.0
    last_state_sig = None
    cached_state = None
    fps_ctx = {}
    cached_fps = None
    last_shown = None
    last_fps_write = 0.0
    waiting_log = 0.0
    log("iniciado: FPS no canto superior direito, programa separado da seta")

    try:
        while True:
            now = time.monotonic()

            if now - last_game_scan >= 0.5:
                game = find_game_window(lib, dpy)
                last_game_scan = now

            # Detector escreve ~7x/s; nao reabrir/analisar a cada frame.
            path, mtime = state_path()
            try:
                size = os.path.getsize(path) if path else -1
            except OSError:
                size = -1
            sig = (path, mtime, size)
            if sig != last_state_sig:
                cached_state = (read_state(path), mtime) if path else (None, mtime)
                last_state_sig = sig

            st = cached_state[0] if cached_state else None
            fresh = bool(path) and (time.time() - mtime <= MAX_STATE_AGE)
            cached_fps = fps_from_state(st, fps_ctx) if fresh else None

            if cached_fps is not None and now - last_fps_write >= 1.0:
                write_fps(cached_fps)
                last_fps_write = now

            if not game:
                if overlay:
                    overlay.destroy()
                    overlay = None
                game_id = 0
                last_shown = None
                if now - waiting_log >= 10.0:
                    log("aguardando a janela do jogo...")
                    waiting_log = now
                time.sleep(0.5)
                continue

            # Recriar se a janela mudou de ID ou tamanho.
            geo_key = (game[0], game[1], game[2])
            if overlay is None or game[0] != game_id or \
                    (overlay and last_shown and last_shown[1] != geo_key):
                if overlay:
                    overlay.destroy()
                overlay = FpsWindow(dpy, lib, xext, shape_ok, black, white,
                                    game[0], game[1], game[2])
                game_id = game[0]
                last_shown = None
                if not overlay.win:
                    time.sleep(0.5)
                    continue
                log("janela do jogo: 0x%x (%dx%d)" % game)

            shown = int(cached_fps) if cached_fps is not None else None
            text = ("%d FPS" % shown) if shown is not None else "-- FPS"
            key = (text, geo_key)
            if key != last_shown or not overlay.mapped:
                overlay.map()
                overlay.draw(text)
                last_shown = key

            time.sleep(1.0 / FPS)
    finally:
        if overlay:
            overlay.destroy()
        lib.XCloseDisplay(dpy)


def start():
    if alive(pid()):
        print("Contador de FPS ja em execucao (pid %d)." % pid())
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
    print("Contador de FPS iniciado (pid %d): canto superior direito." % child)
    return 0


def stop():
    p = pid()
    if alive(p):
        try:
            os.kill(p, signal.SIGTERM)
            print("Contador de FPS encerrado (pid %d)." % p)
        except OSError as exc:
            print("ERRO ao encerrar: %s" % exc)
    else:
        print("Contador de FPS nao estava em execucao.")
    try:
        os.unlink(PID_FILE)
    except OSError:
        pass
    return 0


def status():
    p = pid()
    print("Contador de FPS: %s" %
          ("ativo (pid %d)" % p if alive(p) else "parado"))
    fps = read_fps()
    print("FPS: %s" % fps if fps is not None else "FPS: indisponivel")
    print("state: %s" % state_path()[0])
    print("autostart: %s" % AUTOSTART_FILE)
    return 0


def enable_autostart():
    os.makedirs(AUTOSTART_DIR, exist_ok=True)
    script = os.path.abspath(__file__)
    content = """[Desktop Entry]
Type=Application
Name=Jade FPS
Comment=Contador de FPS sempre ativo no canto superior direito
Exec=python3 %s start
Terminal=false
X-GNOME-Autostart-enabled=true
""" % script
    with open(AUTOSTART_FILE, "w", encoding="utf-8") as fh:
        fh.write(content)
    print("Autostart habilitado: %s" % AUTOSTART_FILE)
    return start()


def disable_autostart():
    try:
        os.unlink(AUTOSTART_FILE)
        print("Autostart removido: %s" % AUTOSTART_FILE)
    except OSError:
        print("Autostart nao estava instalado.")
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "start"
    if cmd in ("start", "--start"):
        return start()
    if cmd in ("stop", "--stop"):
        return stop()
    if cmd in ("status", "--status"):
        return status()
    if cmd in ("enable-autostart", "--enable-autostart", "autostart"):
        return enable_autostart()
    if cmd in ("disable-autostart", "--disable-autostart"):
        return disable_autostart()
    print("Uso: jade_fps.py [start|stop|status|enable-autostart|disable-autostart]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
