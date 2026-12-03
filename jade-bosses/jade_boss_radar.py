#!/usr/bin/env python3
"""Radar de Boss/Elite - Project Jade (Linux/X11).

Desenha um painel dentro da janela do jogo com:
- radar centrado no jogador (mundo XZ);
- marcadores de Boss (vermelho) e Elite (dourado), inclusive fora do alcance;
- lista dos mais proximos com nivel, nome e distancia;
- status da sonda (parada/ativa).

A janela e filha da janela X11 do jogo, com Shape (so o painel aparece e
cliques atravessam). Le apenas ~/.jade-bosses/state.txt, publicado pelo probe
jade_boss_probe.so. Nao altera o jogo nem o servidor.

Uso:
    python3 jade_boss_radar.py            # inicia em segundo plano
    python3 jade_boss_radar.py run        # roda em primeiro plano
    python3 jade_boss_radar.py stop
    python3 jade_boss_radar.py status
"""

from __future__ import annotations

import ctypes
import ctypes.util
import math
import os
import signal
import sys
import time
import urllib.parse

ROOT = os.path.join(os.path.expanduser("~"), ".jade-bosses")
PID_FILE = os.path.join(ROOT, "radar.pid")
LOG_FILE = os.path.join(ROOT, "radar.log")
STATE_PATH = os.environ.get(
    "JADE_BOSS_STATE", os.path.join(ROOT, "state.txt"))
MAX_STATE_AGE = 4.0
FPS = 12
MEMORY_S = float(os.environ.get("JADE_BOSS_MEMORY", "150"))

# Raio do radar em metros (mundo). Ajustavel por ambiente.
RANGE_M = float(os.environ.get("JADE_BOSS_RANGE", "140"))

# Cores (0xRRGGBB - visual TrueColor 24 bits).
COL_BG = 0x0E141C
COL_PANEL = 0x121B26
COL_BORDER = 0x3D5A75
COL_GRID = 0x22344A
COL_TEXT = 0xE6EDF5
COL_DIM = 0x8798AB
COL_PLAYER = 0x35E06A
COL_BOSS = 0xFF3B30
COL_ELITE = 0xFFB300
COL_WARN = 0xFFD23F

ROW_H = 15
MAX_ROWS = 6


# ---- estado ---------------------------------------------------------------
def read_state():
    """Le o state do probe. Devolve dict com player e lista de entradas."""
    out = {"ok": 0, "age": 1e9, "px": 0.0, "py": 0.0, "pz": 0.0,
           "hp": -1, "total": 0, "mobs": [], "dead": set()}
    try:
        mtime = os.path.getmtime(STATE_PATH)
        out["age"] = max(0.0, time.time() - mtime)
        with open(STATE_PATH, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return out

    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("b") and line[1:].partition("=")[0].isdigit():
            key, _, value = line.partition("=")
            parts = value.split(":", 8)
            if len(parts) < 9:
                continue
            try:
                rank = int(parts[0])
                level = int(parts[1])
                hp = int(parts[2])
                x = float(parts[3])
                y = float(parts[4])
                z = float(parts[5])
                dist = float(parts[6])
            except ValueError:
                continue
            name = urllib.parse.unquote(parts[8]) or ("Boss" if rank == 2 else "Elite")
            mob_id = parts[7] or name
            if hp == 0:
                out["dead"].add(str(mob_id))
                continue
            out["mobs"].append({
                "rank": rank, "level": level, "hp": hp,
                "x": x, "y": y, "z": z, "dist": dist,
                "id": mob_id,
                "name": name,
            })
            continue
        # Linha de cabecalho: varios pares chave=valor separados por espaco.
        for token in line.split():
            key, _, value = token.partition("=")
            if not _:
                continue
            try:
                if key in ("ok", "hp", "total", "count"):
                    out[key] = int(float(value))
                elif key in ("px", "py", "pz"):
                    out[key] = float(value)
            except ValueError:
                pass
    return out


def compass(dx, dz):
    """Direcao no plano XZ: 0=N(+Z), 90=E(+X)."""
    ang = math.degrees(math.atan2(dx, dz)) % 360.0
    names = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    return names[int((ang + 22.5) // 45.0) % 8], ang


# ---- X11 ------------------------------------------------------------------
class XPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short)]


class XFontStruct(ctypes.Structure):
    _fields_ = [("ext_data", ctypes.c_void_p), ("fid", ctypes.c_ulong)]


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
    lib.XMoveWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                ctypes.c_int, ctypes.c_int]
    lib.XTranslateCoordinates.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
        ctypes.c_int, ctypes.c_int,
        ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong)]
    lib.XTranslateCoordinates.restype = ctypes.c_int
    lib.XCreateGC.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    lib.XCreateGC.restype = ctypes.c_void_p
    lib.XSetForeground.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    lib.XSetFont.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    lib.XLoadQueryFont.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.XLoadQueryFont.restype = ctypes.c_void_p
    lib.XFillRectangle.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
    lib.XDrawRectangle.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
    lib.XDrawLine.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.XFillPolygon.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.POINTER(XPoint), ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.XDrawLines.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.POINTER(XPoint), ctypes.c_int, ctypes.c_int]
    lib.XFillArc.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint,
        ctypes.c_int, ctypes.c_int]
    lib.XDrawArc.argtypes = lib.XFillArc.argtypes
    lib.XDrawString.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    lib.XSetLineAttributes.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_int,
        ctypes.c_int, ctypes.c_int]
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
                name = ctypes.string_at(hint.res_name).lower() if hint.res_name else b""
                cls = ctypes.string_at(hint.res_class).lower() if hint.res_class else b""
                if hint.res_name:
                    lib.XFree(hint.res_name)
                if hint.res_class:
                    lib.XFree(hint.res_class)
                if b"project jade" not in name and b"project jade" not in cls:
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
                    if best is None or w.value * h.value > best[1] * best[2]:
                        best = (wid, w.value, h.value)
    finally:
        if children:
            lib.XFree(children)
    return best


class RadarWindow:
    def __init__(self, dpy, lib, xext, shape_ok, game_win, pw, ph):
        self.dpy = dpy
        self.lib = lib
        self.xext = xext
        self.shape_ok = shape_ok
        self.game_win = game_win
        self.root = lib.XDefaultRootWindow(dpy)
        self.win = 0
        self.gc = 0
        self.font = 0
        self.mapped = False
        self.pw = pw
        self.ph = ph
        self.screen_x = 0
        self.screen_y = 0

        # Layout do painel (coordenadas locais à janela do overlay).
        self.radius = 140 if min(pw, ph) >= 700 else 105
        self.radius = int(min(self.radius, max(70, min(pw, ph) * 0.18)))
        self.panel_w = 2 * self.radius + 26
        self.rows = MAX_ROWS
        self.panel_h = 24 + 2 * self.radius + 8 + 22 + self.rows * ROW_H + 10
        self.margin = 14
        off_x = max(0, pw - self.panel_w - self.margin)
        off_y = self.margin
        if off_y + self.panel_h > ph:
            off_y = max(0, ph - self.panel_h - self.margin)
        self.x0 = 0
        self.y0 = 0
        self.cx = self.panel_w // 2
        self.cy = 24 + self.radius
        self.off_x = off_x
        self.off_y = off_y

        sx, sy = self._game_screen_pos()
        self.screen_x = sx + off_x
        self.screen_y = sy + off_y

        black = lib.XBlackPixel(dpy, lib.XDefaultScreen(dpy))
        attrs = XSetWindowAttributes()
        attrs.background_pixmap = 0
        attrs.border_pixel = black
        attrs.override_redirect = 1
        self.win = lib.XCreateWindow(
            dpy, self.root, self.screen_x, self.screen_y,
            self.panel_w, self.panel_h, 0, 0, 1, None,
            0x0001 | 0x0008 | 0x0200, ctypes.byref(attrs))
        if not self.win:
            return
        if shape_ok:
            # Nenhuma area de entrada: cliques passam para o jogo.
            xext.XShapeCombineRectangles(
                dpy, self.win, 2, 0, 0, None, 0, 0, 0)
        self.gc = lib.XCreateGC(dpy, self.win, 0, None)
        fontptr = lib.XLoadQueryFont(dpy, b"fixed")
        if fontptr:
            self.font = ctypes.cast(
                fontptr, ctypes.POINTER(XFontStruct)).contents.fid
            lib.XSetFont(dpy, self.gc, self.font)

    def _game_screen_pos(self):
        rx = ctypes.c_int()
        ry = ctypes.c_int()
        child = ctypes.c_ulong()
        ok = self.lib.XTranslateCoordinates(
            self.dpy, self.game_win, self.root, 0, 0,
            ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(child))
        if ok:
            return int(rx.value), int(ry.value)
        return 0, 0

    def reposition(self):
        if not self.win:
            return
        sx, sy = self._game_screen_pos()
        nx, ny = sx + self.off_x, sy + self.off_y
        if nx != self.screen_x or ny != self.screen_y:
            self.screen_x, self.screen_y = nx, ny
            self.lib.XMoveWindow(self.dpy, self.win, nx, ny)

    # -- desenho -----------------------------------------------------------
    def _fg(self, color):
        self.lib.XSetForeground(self.dpy, self.gc, color)

    def _rect(self, x, y, w, h, color, fill=True):
        self._fg(color)
        if fill:
            self.lib.XFillRectangle(self.dpy, self.win, self.gc,
                                    int(x), int(y), int(w), int(h))
        else:
            self.lib.XDrawRectangle(self.dpy, self.win, self.gc,
                                    int(x), int(y), int(w - 1), int(h - 1))

    def _text(self, x, y, s, color):
        self._fg(color)
        try:
            data = str(s).encode("latin-1", "replace")
        except Exception:
            data = b"?"
        self.lib.XDrawString(self.dpy, self.win, self.gc,
                             int(x), int(y), data, len(data))

    def _circle(self, cx, cy, r, color, fill=False):
        self._fg(color)
        func = self.lib.XFillArc if fill else self.lib.XDrawArc
        func(self.dpy, self.win, self.gc, int(cx - r), int(cy - r),
             int(2 * r), int(2 * r), 0, 360 * 64)

    def _poly(self, pts, color, fill=True):
        arr = (XPoint * len(pts))(*[XPoint(int(x), int(y)) for x, y in pts])
        self._fg(color)
        if fill:
            self.lib.XFillPolygon(self.dpy, self.win, self.gc,
                                  arr, len(pts), 1, 0)
        else:
            closed = (XPoint * (len(pts) + 1))(
                *([XPoint(int(x), int(y)) for x, y in pts] + [arr[0]]))
            self.lib.XDrawLines(self.dpy, self.win, self.gc,
                                closed, len(pts) + 1, 0)

    def _shape_mask(self):
        # Janela ja tem tamanho do painel; shape de entrada ja foi aplicado.
        return

    def draw(self, state, remembered=()):
        if not self.win:
            return
        self._shape_mask()
        lib, dpy = self.lib, self.dpy

        # painel
        self._rect(self.x0, self.y0, self.panel_w, self.panel_h, COL_BG)
        self._rect(self.x0 + 1, self.y0 + 1, self.panel_w - 2,
                   self.panel_h - 2, COL_BORDER, fill=False)
        self._text(self.x0 + 10, self.y0 + 16, "BOSS / ELITE", COL_TEXT)
        stale = state["age"] > MAX_STATE_AGE
        status = "sonda parada" if stale or not state.get("ok") else \
                 "ativos %d" % len(state["mobs"])
        self._text(self.x0 + self.panel_w - 10 - len(status) * 6,
                   self.y0 + 16, status, COL_WARN if stale else COL_DIM)

        # radar
        r = self.radius
        cx, cy = self.cx, self.cy
        self._circle(cx, cy, r, COL_GRID)
        self._circle(cx, cy, int(r * 0.66), COL_GRID)
        self._circle(cx, cy, int(r * 0.33), COL_GRID)
        self._fg(COL_GRID)
        lib.XDrawLine(dpy, self.win, self.gc, cx - r, cy, cx + r, cy)
        lib.XDrawLine(dpy, self.win, self.gc, cx, cy - r, cx, cy + r)
        self._text(cx - 3, cy - r - 4, "N", COL_DIM)
        self._text(cx + r + 4, cy + 4, "E", COL_DIM)
        self._text(cx - 3, cy + r + 13, "S", COL_DIM)
        self._text(cx - r - 11, cy + 4, "W", COL_DIM)

        px, pz = state["px"], state["pz"]
        scale = r / max(1.0, RANGE_M)

        mobs = state["mobs"]
        # Linhas guia para os mais proximos (somente dentro do alcance).
        for m in mobs[:MAX_ROWS]:
            dx, dz = m["x"] - px, m["z"] - pz
            d = math.hypot(dx, dz)
            if d > RANGE_M or d < 0.5:
                continue
            sx, sy = cx + dx * scale, cy - dz * scale
            self._fg(0x1E2C3C)
            lib.XDrawLine(dpy, self.win, self.gc, cx, cy, int(sx), int(sy))

        # Marcadores: primeiro os memorizados (ultima posicao vista), depois os
        # fora de alcance (borda) e por fim os visiveis no momento.
        for m, seen_age in remembered:
            dx, dz = m["x"] - px, m["z"] - pz
            d = math.hypot(dx, dz)
            if d > RANGE_M or d < 0.5:
                continue
            sx, sy = cx + dx * scale, cy - dz * scale
            color = 0x7A3B36 if m["rank"] == 2 else 0x7A5A1E
            self._mark(sx, sy, m["rank"], color, hollow=True)
            tag = "%s (visto %ds)" % (short_name(m["name"]), int(seen_age))
            self._text(sx + 8, sy + 4, tag, COL_DIM)

        labels = []
        drawn = 0
        for m in mobs:
            dx, dz = m["x"] - px, m["z"] - pz
            d = math.hypot(dx, dz)
            color = COL_BOSS if m["rank"] == 2 else COL_ELITE
            off = d > RANGE_M
            if off and d > 0.001:
                ux, uz = dx / d, dz / d
                sx = cx + ux * (r - 4)
                sy = cy - uz * (r - 4)
                self._mark(sx, sy, m["rank"], color, hollow=True)
                continue
            sx, sy = cx + dx * scale, cy - dz * scale
            self._mark(sx, sy, m["rank"], color, hollow=False)
            if drawn < MAX_ROWS:
                labels.append((sx, sy, m, color))
            drawn += 1

        # Rotulos dos mais proximos, evitando cobrir o centro.
        for sx, sy, m, color in labels:
            tag = "%s Lv%d %.0fm" % (short_name(m["name"]), m["level"], m["dist"])
            tw = len(tag) * 6
            tx = sx + 9
            if tx + tw > self.x0 + self.panel_w - 4:
                tx = sx - 9 - tw
            ty = sy - 6
            if ty < self.y0 + 28:
                ty = sy + 14
            # sombra
            self._text(tx + 1, ty + 1, tag, COL_BG)
            self._text(tx, ty, tag, color)

        # jogador
        self._circle(cx, cy, 4, COL_PLAYER, fill=True)
        self._circle(cx, cy, 6, COL_PLAYER)

        # lista
        ly = self.y0 + 24 + 2 * r + 14
        self._fg(COL_BORDER)
        lib.XDrawLine(dpy, self.win, self.gc, self.x0 + 8, ly - 6,
                      self.x0 + self.panel_w - 8, ly - 6)
        if not mobs:
            self._text(self.x0 + 12, ly + 4,
                       "nenhum boss/elite por perto" if not stale
                       else "aguardando a sonda...", COL_DIM)
        for i, m in enumerate(mobs[:self.rows]):
            y = ly + 4 + i * ROW_H
            color = COL_BOSS if m["rank"] == 2 else COL_ELITE
            tag = "B" if m["rank"] == 2 else "E"
            self._text(self.x0 + 10, y, tag, color)
            self._text(self.x0 + 24, y, "Lv%-3d" % m["level"], COL_DIM)
            name = short_name(m["name"])[:22]
            self._text(self.x0 + 58, y, name, COL_TEXT)
            card, _ = compass(m["x"] - px, m["z"] - pz)
            right = "%s %5.0fm" % (card, m["dist"])
            self._text(self.x0 + self.panel_w - 10 - len(right) * 6,
                       y, right, COL_DIM)

        lib.XFlush(dpy)

    def _mark(self, sx, sy, rank, color, hollow):
        if rank == 2:  # Boss: triangulo
            pts = [(sx, sy - 7), (sx - 6, sy + 5), (sx + 6, sy + 5)]
            if hollow:
                self._poly(pts, color, fill=False)
            else:
                self._poly(pts, color, fill=True)
                self._poly(pts, COL_BG, fill=False)
        else:          # Elite: losango
            pts = [(sx, sy - 6), (sx + 6, sy), (sx, sy + 6), (sx - 6, sy)]
            if hollow:
                self._poly(pts, color, fill=False)
            else:
                self._poly(pts, color, fill=True)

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
        if self.gc:
            self.lib.XFreeGC(self.dpy, self.gc)
            self.gc = 0
        if self.win:
            self.lib.XDestroyWindow(self.dpy, self.win)
            self.win = 0


def short_name(name):
    name = name.strip()
    for suffix in (" (Boss)", " (Elite)", " (Hard)", " (Medium)", " (Small)",
                   " (Farm)"):
        if name.lower().endswith(suffix.lower()):
            name = name[:-len(suffix)]
    return name.strip() or "?"


def update_tracker(tracker, state, now):
    """Guarda a ultima posicao vista de cada boss/elite vivo (por netid/nome)."""
    if state["age"] > MAX_STATE_AGE or not state.get("ok"):
        return
    dead = state.get("dead") or set()
    for key in dead:
        tracker.pop(str(key), None)
    live = set()
    for m in state["mobs"]:
        key = str(m.get("id") or m["name"])
        live.add(key)
        entry = dict(m)
        entry["last"] = now
        tracker[key] = entry
    for key in list(tracker):
        if key not in live and now - tracker[key]["last"] > MEMORY_S * 2:
            del tracker[key]


def remembered_entries(tracker, state, now):
    live = {str(m.get("id") or m["name"]) for m in state["mobs"]}
    out = []
    for key, entry in tracker.items():
        if key in live:
            continue
        age = now - entry["last"]
        if age > MEMORY_S:
            continue
        out.append((entry, age))
    out.sort(key=lambda item: item[1])
    return out


# ---- loop -----------------------------------------------------------------
def log(msg):
    try:
        os.makedirs(ROOT, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except OSError:
        pass


def run():
    if sys.platform == "win32":
        raise RuntimeError("o radar e exclusivo da versao Linux/X11")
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

    overlay = None
    game = None
    game_id = 0
    game_size = (0, 0)
    last_scan = 0.0
    last_state = 0.0
    cached = None
    tracker = {}
    last_player = None
    log("iniciado: state=%s range=%.0fm" % (STATE_PATH, RANGE_M))

    try:
        while True:
            now = time.monotonic()
            if now - last_scan >= 0.5:
                found = find_game_window(lib, dpy)
                if found:
                    game = found
                last_scan = now

            if now - last_state >= 0.12:
                cached = read_state()
                last_state = now
                if cached["age"] <= MAX_STATE_AGE and cached.get("ok"):
                    # Mudanca grande de posicao (troca de zona/teleporte):
                    # descarta memorias antigas para nao criar fantasmas.
                    if last_player and math.hypot(
                            cached["px"] - last_player[0],
                            cached["pz"] - last_player[1]) > 500.0:
                        tracker.clear()
                    last_player = (cached["px"], cached["pz"])
                    update_tracker(tracker, cached, now)
                else:
                    tracker.clear()
                    cached["mobs"] = []
                    cached["dead"] = set()
            state = cached or read_state()

            if game and (game[0] != game_id or (game[1], game[2]) != game_size):
                if overlay:
                    overlay.destroy()
                overlay = RadarWindow(dpy, lib, xext, shape_ok,
                                      game[0], game[1], game[2])
                game_id, game_size = game[0], (game[1], game[2])
                log("janela do jogo 0x%x %dx%d" % (game[0], game[1], game[2]))

            if overlay and overlay.win and game:
                overlay.reposition()
                overlay.map()
                overlay.draw(state, remembered_entries(tracker, state, now))
            time.sleep(1.0 / FPS)
    finally:
        if overlay:
            overlay.destroy()
        lib.XCloseDisplay(dpy)


# ---- ciclo de vida --------------------------------------------------------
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
        print("Radar ja em execucao (pid %d)." % p)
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
    print("Radar iniciado (pid %d)." % child)
    return 0


def stop():
    p = pid()
    if not alive(p):
        print("Radar nao estava em execucao.")
    else:
        try:
            os.kill(p, signal.SIGTERM)
            print("Radar encerrado (pid %d)." % p)
        except OSError as exc:
            print("ERRO ao encerrar: %s" % exc)
    try:
        os.unlink(PID_FILE)
    except OSError:
        pass
    return 0


def status():
    p = pid()
    print("Radar: %s" % ("ativo (pid %d)" % p if alive(p) else "parado"))
    print("  state: %s" % STATE_PATH)
    st = read_state()
    print("  sonda: %s (%.1fs)" % (
        "ativa" if st["age"] <= MAX_STATE_AGE and st.get("ok") else "parada",
        st["age"]))
    print("  jogador: (%.1f, %.1f, %.1f) hp=%d" % (
        st["px"], st["py"], st["pz"], st["hp"]))
    print("  mobs vistos: %d | boss/elite: %d" % (
        st["total"], len(st["mobs"])))
    for m in st["mobs"][:8]:
        print("   %s Lv%d %s  %.0fm" % (
            "BOSS " if m["rank"] == 2 else "ELITE", m["level"],
            short_name(m["name"]), m["dist"]))
    return 0


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "start"
    if action == "run":
        try:
            run()
        except KeyboardInterrupt:
            pass
        return 0
    if action in ("start", "on"):
        return start()
    if action in ("stop", "off"):
        return stop()
    if action in ("status", "info"):
        return status()
    print("Uso: jade_boss_radar.py [start|stop|status|run]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
