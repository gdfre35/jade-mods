#!/usr/bin/env python3
"""Seta para o mob mais proximo - Project Jade (Linux/X11).

Modulo independente do modo camera: nao patcha DLL/cenas, nao usa mouse look
e nao mexe no servidor. Le apenas o estado publicado pelo detector do jade-bot
(posicao do player, do mob mais proximo e campo 'found') e desenha uma seta
amarela dentro da janela do jogo.

A janela da seta e filha da janela X11 do jogo, entao ela fica visivel somente
dentro dela: se o jogo for minimizado, movido ou fechado, a seta vai junto.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import math
import os
import signal
import sys
import time

ROOT = os.path.join(os.path.expanduser("~"), ".jade-camera")
PID_FILE = os.path.join(ROOT, "arrow.pid")
LOG_FILE = os.path.join(ROOT, "arrow.log")

# State do jade-bot (o mais recente dos caminhos possiveis e usado).
STATE_ENV = "JADE_SOUND_BOT_STATE"
BOT_STATE = os.path.join(os.path.expanduser("~"), ".jade-bot", "bot_state.txt")
EXTRA_STATES = ("/tmp/jade-bot-state.txt",)

# FPS do jogo fica em programa separado: jade_fps.py. A seta nao desenha FPS.

# Modo camera desligado: direcao "a frente" da camera isometrica original
# no plano XZ do mundo. Se a camera 1a pessoa for reativada, use 0.0 aqui.
BASE_FORWARD_DEG = 45.0
MAX_STATE_AGE = 2.5       # segundos; acima disso o estado e considerado velho
FPS = 20

# Janela e seta.
WIN_W = 128
WIN_H = 128
TOP_MARGIN = 70
# Seta da imagem: cabeca triangula aberta (so a borda) + haste fina vazada.
# Medidas em pixels relativas ao centro de rotacao da janela 128x128.
ARROW_TIP_Y = -56              # ponta da cabeca
ARROW_HEAD_BASE_Y = 2          # base da cabeca
ARROW_HEAD_HALF = 38           # meia-largura da cabeca
ARROW_HEAD_INNER_TIP_Y = -52   # vazado da cabeca
ARROW_HEAD_INNER_BASE_Y = -1
ARROW_HEAD_INNER_HALF = 35

ARROW_SHAFT_TOP_Y = -4         # a haste entra um pouco dentro da cabeca
ARROW_SHAFT_BOTTOM_Y = 48
ARROW_SHAFT_HALF = 12          # meia-largura externa da haste
ARROW_SHAFT_INNER_HALF = 9     # meia-largura interna (vazada)
ARROW_SHAFT_BOTTOM_THICK = 3

ARROW_COLOR = 0xFFCC00         # amarelo para ficar visivel no jogo


def log(msg):
    os.makedirs(ROOT, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write("%s\n" % msg)


def state_path():
    """Devolve (caminho, mtime) do state do bot mais recente."""
    candidates = []
    env = os.environ.get(STATE_ENV)
    if env:
        candidates.append(env)
    candidates.append(BOT_STATE)
    candidates.extend(EXTRA_STATES)
    best = ("", -1.0)
    for path in candidates:
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if mtime > best[1]:
            best = (path, mtime)
    return best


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


def wrap(degrees):
    return (degrees + 180.0) % 360.0 - 180.0


def relative_angle(px, pz, mx, mz):
    """Angulo da seta na tela: 0 = a frente, + = direita, - = esquerda."""
    target = math.degrees(math.atan2(mx - px, mz - pz))
    return wrap(target - BASE_FORWARD_DEG)


def target_info(cached=None):
    """Devolve (angulo, distancia) ou None se nao houver alvo valido.

    `cached` e opcional: (state ja lido, mtime). Evita reabrir o arquivo a
    cada frame quando o detector ainda nao escreveu de novo.
    """
    if cached is None:
        path, mtime = state_path()
        if not path or time.time() - mtime > MAX_STATE_AGE:
            return None
        st = read_state(path)
    else:
        st, mtime = cached
        if time.time() - mtime > MAX_STATE_AGE:
            return None
    if st.get("ok", 1.0) != 1.0 or st.get("found", 0.0) != 1.0:
        return None
    try:
        px = float(st["px"])
        pz = float(st["pz"])
        mx = float(st["mx"])
        mz = float(st["mz"])
    except (KeyError, ValueError, TypeError):
        return None
    angle = relative_angle(px, pz, mx, mz)
    dist = math.sqrt(max(0.0, float(st.get("dist2", 0.0) or 0.0)))
    return angle, dist


# FPS separado vive em jade_fps.py; a seta nao le nem escreve FPS.

# ---- X11 ------------------------------------------------------------------
class XPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short)]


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
    # c_char_p vira bytes ao ser lido e perde o ponteiro original para XFree.
    _fields_ = [("res_name", ctypes.c_void_p), ("res_class", ctypes.c_void_p)]


XErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


# Ignora BadWindow/BadPixmap racos periódicos quando o jogo fecha/reabre.
_x_error_handler = XErrorHandler(lambda dpy, event: 0)


def rotate_points(points, angle_deg):
    cx, cy = WIN_W // 2, WIN_H // 2
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    out = []
    for x, y in points:
        dx, dy = x - cx, y - cy
        # rotacao no sentido horario em coordenadas de tela (y para baixo)
        out.append(XPoint(int(round(cx + dx * ca - dy * sa)),
                          int(round(cy + dx * sa + dy * ca))))
    return (XPoint * len(out))(*out)


def rotated_arrow(angle_deg):
    """Seta da imagem: lista de (poligono, preenchido) apos a rotacao.

    A cabeca e um triangulo cheio com um triangulo menor recortado, deixando
    so a borda. A haste sao duas barras verticais e uma barra inferior, tambem
    vazadas por dentro, como na referencia.
    """
    cx, cy = WIN_W // 2, WIN_H // 2

    def poly(points):
        return rotate_points(points, angle_deg)

    outer_head = poly((
        (cx, cy + ARROW_TIP_Y),
        (cx - ARROW_HEAD_HALF, cy + ARROW_HEAD_BASE_Y),
        (cx + ARROW_HEAD_HALF, cy + ARROW_HEAD_BASE_Y),
    ))
    inner_head = poly((
        (cx, cy + ARROW_HEAD_INNER_TIP_Y),
        (cx - ARROW_HEAD_INNER_HALF, cy + ARROW_HEAD_INNER_BASE_Y),
        (cx + ARROW_HEAD_INNER_HALF, cy + ARROW_HEAD_INNER_BASE_Y),
    ))

    shaft_l = poly((
        (cx - ARROW_SHAFT_HALF, cy + ARROW_SHAFT_TOP_Y),
        (cx - ARROW_SHAFT_INNER_HALF, cy + ARROW_SHAFT_TOP_Y),
        (cx - ARROW_SHAFT_INNER_HALF, cy + ARROW_SHAFT_BOTTOM_Y),
        (cx - ARROW_SHAFT_HALF, cy + ARROW_SHAFT_BOTTOM_Y),
    ))
    shaft_r = poly((
        (cx + ARROW_SHAFT_INNER_HALF, cy + ARROW_SHAFT_TOP_Y),
        (cx + ARROW_SHAFT_HALF, cy + ARROW_SHAFT_TOP_Y),
        (cx + ARROW_SHAFT_HALF, cy + ARROW_SHAFT_BOTTOM_Y),
        (cx + ARROW_SHAFT_INNER_HALF, cy + ARROW_SHAFT_BOTTOM_Y),
    ))
    shaft_bottom = poly((
        (cx - ARROW_SHAFT_HALF, cy + ARROW_SHAFT_BOTTOM_Y - ARROW_SHAFT_BOTTOM_THICK),
        (cx + ARROW_SHAFT_HALF, cy + ARROW_SHAFT_BOTTOM_Y - ARROW_SHAFT_BOTTOM_THICK),
        (cx + ARROW_SHAFT_HALF, cy + ARROW_SHAFT_BOTTOM_Y),
        (cx - ARROW_SHAFT_HALF, cy + ARROW_SHAFT_BOTTOM_Y),
    ))

    # A ordem importa: o vazado da cabeca vem antes da haste, para que as
    # barras da haste aparecam dentro da cabeca, como na imagem.
    return (
        (outer_head, True),
        (inner_head, False),
        (shaft_l, True),
        (shaft_r, True),
        (shaft_bottom, True),
    )


def setup_x11(lib):
    lib.XSetErrorHandler.argtypes = [XErrorHandler]
    lib.XSetErrorHandler(_x_error_handler)
    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.restype = ctypes.c_ulong
    lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
    lib.XDefaultScreen.restype = ctypes.c_int
    lib.XBlackPixel.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XBlackPixel.restype = ctypes.c_ulong
    lib.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XDisplayWidth.restype = ctypes.c_uint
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
    lib.XFillPolygon.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.POINTER(XPoint), ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.XFillRectangle.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]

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


class ArrowWindow:
    """Janela filha do jogo: so aparece dentro dele."""

    def __init__(self, dpy, lib, xext, shape_ok, black, parent, pw, ph):
        self.dpy = dpy
        self.lib = lib
        self.xext = xext
        self.shape_ok = shape_ok
        self.win = 0
        self.mask = 0
        self.mask_gc = 0
        self.gc = 0
        self.mapped = False

        attrs = XSetWindowAttributes()
        attrs.background_pixmap = 0       # sem fundo preto
        attrs.border_pixel = black
        attrs.override_redirect = 1
        xpos = max(0, (pw - WIN_W) // 2)
        ypos = min(TOP_MARGIN, max(0, ph - WIN_H))

        self.win = lib.XCreateWindow(
            dpy, parent, xpos, ypos, WIN_W, WIN_H, 0, 0, 1, None,
            0x0001 | 0x0008 | 0x0200, ctypes.byref(attrs))  # BackPixmap/Border/Override
        if not self.win:
            return

        if shape_ok:
            # Cliques passam através da janela da seta.
            xext.XShapeCombineRectangles(
                dpy, self.win, 2, 0, 0, None, 0, 0, 0)  # ShapeInput / Set

        self.mask = lib.XCreatePixmap(dpy, self.win, WIN_W, WIN_H, 1)
        if self.mask:
            self.mask_gc = lib.XCreateGC(dpy, self.mask, 0, None)
        self.gc = lib.XCreateGC(dpy, self.win, 0, None)

    def draw(self, angle, black):
        if not self.win:
            return
        parts = rotated_arrow(angle)

        # Atualiza a forma: so a borda da cabeca e as barras da haste aparecem.
        if self.mask and self.mask_gc:
            self.lib.XSetForeground(self.dpy, self.mask_gc, 0)
            self.lib.XFillRectangle(self.dpy, self.mask, self.mask_gc,
                                    0, 0, WIN_W, WIN_H)
            for points, filled in parts:
                self.lib.XSetForeground(self.dpy, self.mask_gc,
                                        1 if filled else 0)
                self.lib.XFillPolygon(self.dpy, self.mask, self.mask_gc,
                                      points, len(points), 1, 0)  # Convex

            if self.shape_ok:
                self.xext.XShapeCombineMask(
                    self.dpy, self.win, 0, 0, 0, self.mask, 0, 0)

        if self.gc:
            if self.shape_ok:
                self.lib.XSetForeground(self.dpy, self.gc, black)
                self.lib.XFillRectangle(self.dpy, self.win, self.gc,
                                        0, 0, WIN_W, WIN_H)
            else:
                self.lib.XClearWindow(self.dpy, self.win)
            for points, filled in parts:
                self.lib.XSetForeground(self.dpy, self.gc,
                                        ARROW_COLOR if filled else black)
                self.lib.XFillPolygon(self.dpy, self.win, self.gc,
                                      points, len(points), 1, 0)

        self.lib.XFlush(self.dpy)

    def map(self):
        if self.win and not self.mapped:
            self.lib.XMapRaised(self.dpy, self.win)
            self.mapped = True
        elif self.win:
            self.lib.XRaiseWindow(self.dpy, self.win)

    def unmap(self):
        if self.win and self.mapped:
            self.lib.XUnmapWindow(self.dpy, self.win)
            self.lib.XFlush(self.dpy)
            self.mapped = False

    def destroy(self):
        self.unmap()
        if self.mask_gc:
            self.lib.XFreeGC(self.dpy, self.mask_gc)
            self.mask_gc = 0
        if self.mask:
            self.lib.XFreePixmap(self.dpy, self.mask)
            self.mask = 0
        if self.gc:
            self.lib.XFreeGC(self.dpy, self.gc)
            self.gc = 0

        if self.win:
            self.lib.XDestroyWindow(self.dpy, self.win)
            self.win = 0


def run():
    if sys.platform == "win32":
        raise RuntimeError("a seta e exclusiva da versao Linux/X11")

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

    black = lib.XBlackPixel(dpy, lib.XDefaultScreen(dpy))
    overlay = None
    game_id = 0
    game = None
    last_game_scan = 0.0
    last_log = 0.0
    waiting_log = 0.0
    last_state_sig = None
    cached_state = None
    last_draw_sig = None
    log("iniciado: state=%s (somente na janela do jogo)" % state_path()[0])
    try:
        while True:
            now = time.monotonic()

            # Procurar a janela do jogo e caro em X11: varredura completa
            # apenas 2x por segundo; o ID fica em cache entre elas.
            if now - last_game_scan >= 0.5:
                game = find_game_window(lib, dpy)
                last_game_scan = now

            # O detector escreve ~7x/s; nao reabrir/analisar o state a cada
            # frame. A idade (para esconder a seta) ainda e checada sempre.
            path, mtime = state_path()
            try:
                size = os.path.getsize(path) if path else -1
            except OSError:
                size = -1
            sig = (path, mtime, size)
            if sig != last_state_sig:
                cached_state = (read_state(path), mtime) if path else (None, mtime)
                last_state_sig = sig
            info = target_info(cached_state)


            if (not game or game[0] != game_id) and overlay:
                overlay.destroy()
                overlay = None
                game_id = 0
                last_draw_sig = None
            if game and game[0] != game_id:
                overlay = ArrowWindow(dpy, lib, xext, shape_ok, black,
                                      game[0], game[1], game[2])
                game_id = game[0]
                last_draw_sig = None
                log("janela do jogo: 0x%x (%dx%d)" % game)

            if info is not None and overlay and overlay.win:
                angle, dist = info
                draw_sig = (angle, dist, game_id)
                # Redesenhar so quando o alvo muda (ou a janela reaparece).
                if draw_sig != last_draw_sig or not overlay.mapped:
                    overlay.map()
                    overlay.draw(angle, black)
                    last_draw_sig = draw_sig
                if now - last_log >= 2.0:
                    log("alvo: %.0f graus, %.1fm" % (angle, dist))
                    last_log = now
            else:
                if overlay:
                    overlay.unmap()
                last_draw_sig = None
                if not game and now - waiting_log >= 10.0:
                    log("aguardando a janela do jogo...")
                    waiting_log = now
            time.sleep(1.0 / FPS)
    finally:
        if overlay:
            overlay.destroy()
        lib.XCloseDisplay(dpy)


# ---- ciclo de vida ---------------------------------------------------------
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
    p = pid()
    if alive(p):
        print("Seta ja em execucao (pid %d)." % p)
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
    print("Seta iniciada (pid %d)." % child)
    return 0


def stop():
    p = pid()
    if not alive(p):
        print("Seta nao estava em execucao.")
    else:
        try:
            os.kill(p, signal.SIGTERM)
            print("Seta encerrada (pid %d)." % p)
        except OSError as exc:
            print("ERRO ao encerrar: %s" % exc)
    try:
        os.unlink(PID_FILE)
    except OSError:
        pass
    return 0


def status():
    p = pid()
    state = "ativa (pid %d)" % p if alive(p) else "parada"
    print("Seta: %s" % state)
    print("  state do bot: %s" % state_path()[0])
    info = target_info()
    if info:
        print("  alvo: %.0f graus, %.1fm" % info)
    else:
        print("  alvo: nenhum (jade-bot nao esta publicando posicao)")
    return 0


def command(action="start"):
    if action in ("start", "on", "enable"):
        return start()
    if action in ("stop", "off", "disable"):
        return stop()
    if action in ("status", "info"):
        return status()
    print("Uso: arrow_overlay.py [start|stop|status]")
    return 2


def main():
    return command(sys.argv[1] if len(sys.argv) > 1 else "start")


if __name__ == "__main__":
    raise SystemExit(main())
