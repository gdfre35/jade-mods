#!/usr/bin/env python3
"""Bot local de farm — F9 liga/desliga.

Nao chama API do Unity: le o estado publicado pelo detector (vida, XP e
posicao do mob mais proximo) e envia eventos de teclado/mouse para a janela
do jogo (XTest no Linux/Wine, user32 no Windows).

O ataque e feito pelo proprio jogo com o botao direito segurado, entao o XP
vem das mortes reais. Uso somente em single-player/privado.
"""

import ctypes
import ctypes.util
import json
import math
import os
import re
import sys
import threading
import time
from urllib.parse import unquote

IS_WIN = sys.platform == "win32"
BASE = os.environ.get("JADE_SOUND_BASE", os.path.dirname(os.path.abspath(__file__)))
USERDIR = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    if IS_WIN else os.path.expanduser("~"), ".jade-bot")
STATE_PATH = os.environ.get("JADE_SOUND_BOT_STATE") or os.path.join(
    USERDIR, "bot_state.txt")
CMD_PATH = os.environ.get("JADE_SOUND_BOT_CMD") or (STATE_PATH + ".cmd")
SETTINGS_FILE = os.environ.get("JADE_BOT_SETTINGS") or os.path.join(
    BASE, "bot-settings.json")

E_INTERVAL = float(os.environ.get("JADE_SOUND_BOT_E_INTERVAL", "5") or 5)
Q_HP_PERCENT = float(os.environ.get("JADE_SOUND_BOT_Q_HP_PERCENT", "50") or 50)
Q_COOLDOWN = float(os.environ.get("JADE_SOUND_BOT_Q_COOLDOWN", "3") or 3)
APPROACH_RANGE = float(os.environ.get("JADE_SOUND_BOT_RANGE", "3.2") or 3.2)
CALIBRATE_SECONDS = float(os.environ.get("JADE_SOUND_BOT_CALIBRATE_SECONDS", "1.2") or 1.2)
RECLICK = os.environ.get("JADE_SOUND_BOT_RECLICK", "1").lower() not in ("0", "false", "no")
SWEEP = os.environ.get("JADE_SOUND_BOT_SWEEP", "1").lower() not in ("0", "false", "no")

# Raio de atuacao em torno do ponto onde o bot foi ligado (0 = sem limite).
FARM_RADIUS = float(os.environ.get("JADE_SOUND_BOT_FARM_RADIUS", "30") or 30)
# Coleta de drops. A lista vazia significa "pegar todos os itens".
COLLECT = os.environ.get("JADE_SOUND_BOT_COLLECT", "1").lower() not in (
    "0", "false", "no", "off")
COLLECT_ITEMS = [
    p.strip().lower()
    for p in re.split(r"[;,]", os.environ.get("JADE_SOUND_BOT_COLLECT_ITEMS", ""))
    if p.strip()
]
# Botao usado para atacar: "right" (padrao antigo) ou "left".
ATTACK_BUTTON = os.environ.get("JADE_SOUND_BOT_ATTACK_BUTTON", "right").strip().lower()
if ATTACK_BUTTON not in ("left", "right"):
    ATTACK_BUTTON = "right"
# Voltar ao ponto de ativacao depois de morrer, em vez de desligar.
RETURN_ON_DEATH = os.environ.get(
    "JADE_SOUND_BOT_RETURN_ON_DEATH", "1").lower() not in ("0", "false", "no")
RETURN_TIMEOUT = float(os.environ.get("JADE_SOUND_BOT_RETURN_TIMEOUT", "180") or 180)
PICKUP_ATTEMPTS = int(float(os.environ.get("JADE_SOUND_BOT_PICKUP_ATTEMPTS", "4") or 4))
LOOT_AGE_MS = float(os.environ.get("JADE_SOUND_BOT_LOOT_AGE", "180000") or 180000)
# Por padrao, NAO rouba foco: pausa quando o jogo nao esta em foco.
AUTO_FOCUS = os.environ.get("JADE_SOUND_BOT_AUTO_FOCUS", "0").lower() in (
    "1", "true", "yes", "on")
# Anti-travamento: tenta se soltar se nao fizer progresso.
UNSTUCK = os.environ.get("JADE_SOUND_BOT_UNSTUCK", "1").lower() not in (
    "0", "false", "no", "off")
UNSTUCK_SECONDS = float(os.environ.get("JADE_SOUND_BOT_UNSTUCK_SECONDS", "3") or 3)

_last_settings_mtime = 0.0
_last_settings_check = 0.0


def _cfg_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    if value is None:
        return default
    return bool(value)


def maybe_reload_settings(force=False):
    """Recarrega bot-settings.json quando ele mudar (hot-reload)."""
    global _last_settings_mtime, _last_settings_check
    global E_INTERVAL, Q_HP_PERCENT, Q_COOLDOWN, APPROACH_RANGE
    global CALIBRATE_SECONDS, RECLICK, SWEEP, FARM_RADIUS
    global COLLECT, COLLECT_ITEMS, ATTACK_BUTTON
    global RETURN_ON_DEATH, RETURN_TIMEOUT, AUTO_FOCUS
    global UNSTUCK, UNSTUCK_SECONDS
    now = time.monotonic()
    if not force and now - _last_settings_check < 2.0:
        return False
    _last_settings_check = now
    try:
        mtime = os.path.getmtime(SETTINGS_FILE)
    except OSError:
        return False
    if not force and mtime == _last_settings_mtime:
        return False
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return False
    except Exception:
        return False
    _last_settings_mtime = mtime

    def num(key, default, lo, hi):
        try:
            v = float(data.get(key, default))
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, v))

    E_INTERVAL = num("e_interval_s", E_INTERVAL, 0.5, 120.0)
    Q_HP_PERCENT = num("q_hp_percent", Q_HP_PERCENT, 0.0, 100.0)
    Q_COOLDOWN = num("q_cooldown_s", Q_COOLDOWN, 0.0, 120.0)
    APPROACH_RANGE = num("approach_range", APPROACH_RANGE, 0.5, 30.0)
    CALIBRATE_SECONDS = num("calibrate_seconds", CALIBRATE_SECONDS, 0.2, 10.0)
    FARM_RADIUS = num("farm_radius", FARM_RADIUS, 0.0, 500.0)
    RETURN_TIMEOUT = num("return_timeout_s", RETURN_TIMEOUT, 10.0, 1800.0)
    RECLICK = _cfg_bool(data.get("reclick", RECLICK), RECLICK)
    SWEEP = _cfg_bool(data.get("sweep", SWEEP), SWEEP)
    COLLECT = _cfg_bool(data.get("collect", COLLECT), COLLECT)
    RETURN_ON_DEATH = _cfg_bool(data.get("return_on_death", RETURN_ON_DEATH),
                                RETURN_ON_DEATH)
    AUTO_FOCUS = _cfg_bool(data.get("auto_focus", AUTO_FOCUS), AUTO_FOCUS)
    UNSTUCK = _cfg_bool(data.get("unstuck", UNSTUCK), UNSTUCK)
    UNSTUCK_SECONDS = num("unstuck_seconds", UNSTUCK_SECONDS, 1.0, 30.0)
    items = str(data.get("collect_items", "") or "")
    COLLECT_ITEMS = [p.strip().lower() for p in re.split(r"[;,]", items) if p.strip()]
    ab = str(data.get("attack_button", ATTACK_BUTTON) or "right").strip().lower()
    if ab in ("left", "right"):
        ATTACK_BUTTON = ab
    return True


def log(msg):
    sys.stderr.write("[bot] %s\n" % msg)
    sys.stderr.flush()


def read_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8", errors="replace") as fh:
            parts = fh.read().split()
        out = {}
        for p in parts:
            if "=" in p:
                k, v = p.split("=", 1)
                try:
                    out[k] = float(v)
                except ValueError:
                    out[k] = v
        return out
    except OSError:
        return {}


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def state_groups(st, prefix):
    """Le chaves repetidas (mob0, mob1, ...) publicadas pelo detector."""
    out = []
    i = 0
    while True:
        key = "%s%d" % (prefix, i)
        if key not in st:
            break
        out.append(st[key])
        i += 1
    return out


def read_mobs(st):
    """Lista de mobs: (x, y, z, hp, atacando_jogador, netId)."""
    mobs = []
    for raw in state_groups(st, "mob"):
        parts = str(raw).split(":")
        if len(parts) < 6:
            continue
        try:
            mobs.append({
                "x": float(parts[0]), "y": float(parts[1]), "z": float(parts[2]),
                "hp": float(parts[3]), "target": int(float(parts[4])),
                "id": str(parts[5]),
            })
        except ValueError:
            continue
    return mobs


def read_drops(st):
    """Lista de drops: id, nome e (quando conhecida) posicao estimada."""
    drops = []
    for raw in state_groups(st, "drop"):
        parts = str(raw).split(":", 4)
        if len(parts) < 5:
            continue
        try:
            drop_id = int(float(parts[0]))
            has = int(float(parts[1]))
            x = float(parts[2])
            z = float(parts[3])
        except ValueError:
            continue
        drops.append({"id": drop_id, "name": unquote(parts[4]),
                      "x": x, "z": z, "has": bool(has)})
    return drops


def read_deaths(st):
    """Locais recentes de morte: (x, z, idade_ms)."""
    spots = []
    for raw in state_groups(st, "death"):
        parts = str(raw).split(":")
        if len(parts) < 3:
            continue
        try:
            spots.append((float(parts[0]), float(parts[1]), float(parts[2])))
        except ValueError:
            continue
    return spots


def send_pickup(drop_id):
    """Pede ao detector que envie CmdPickupLoot para este drop."""
    tmp = CMD_PATH + ".new"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("pickup %d\n" % int(drop_id))
        os.replace(tmp, CMD_PATH)
        return True
    except OSError:
        return False


class Input:
    """Eventos sinteticos de teclado/mouse, sem dependencias externas."""

    def __init__(self):
        self.center = (0, 0)
        self.held = set()
        self.game_wid = 0
        if IS_WIN:
            self.u32 = ctypes.windll.user32
            self.u32.GetForegroundWindow.restype = ctypes.c_void_p
            self.u32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
            self.u32.GetWindowTextW.argtypes = [
                ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
            self.u32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
            self.u32.FindWindowW.restype = ctypes.c_void_p
            self.u32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            self.u32.SetForegroundWindow.restype = ctypes.c_int
            self.center = (self.u32.GetSystemMetrics(0) // 2,
                           self.u32.GetSystemMetrics(1) // 2)
            self.keys = {"w": 0x57, "a": 0x41, "s": 0x53, "d": 0x44,
                         "e": 0x45, "q": 0x51, "space": 0x20}
        else:
            self.x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
            self.xtst = ctypes.CDLL(ctypes.util.find_library("Xtst") or "libXtst.so.6")
            self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.x11.XOpenDisplay.restype = ctypes.c_void_p
            self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            self.x11.XKeysymToKeycode.restype = ctypes.c_uint
            self.x11.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
            self.x11.XDisplayWidth.restype = ctypes.c_int
            self.x11.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
            self.x11.XDisplayHeight.restype = ctypes.c_int
            self.x11.XFlush.argtypes = [ctypes.c_void_p]
            self.xtst.XTestFakeKeyEvent.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
            self.xtst.XTestFakeButtonEvent.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
            self.xtst.XTestFakeMotionEvent.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
            self.dpy = self.x11.XOpenDisplay(None)
            self.root = 0
            self.atom_active = self.atom_name = self.atom_wmname = 0
            self.atom_client_list = 0
            if self.dpy:
                self.center = (self.x11.XDisplayWidth(self.dpy, 0) // 2,
                               self.x11.XDisplayHeight(self.dpy, 0) // 2)
                # Nao deixa um BadWindow derrubar o daemon se a janela mudar.
                self._err_handler = ctypes.CFUNCTYPE(
                    ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda *_: 0)
                self.x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
                self.x11.XSetErrorHandler(
                    ctypes.cast(self._err_handler, ctypes.c_void_p))
                self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
                self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
                self.root = self.x11.XDefaultRootWindow(self.dpy)
                self.x11.XInternAtom.argtypes = [
                    ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
                self.x11.XInternAtom.restype = ctypes.c_ulong
                self.x11.XGetWindowProperty.argtypes = [
                    ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                    ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
                    ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
                    ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                    ctypes.POINTER(ctypes.c_void_p)]
                self.x11.XGetWindowProperty.restype = ctypes.c_int
                self.x11.XFree.argtypes = [ctypes.c_void_p]
                self.x11.XGetInputFocus.argtypes = [
                    ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong),
                    ctypes.POINTER(ctypes.c_int)]
                self.x11.XSetInputFocus.argtypes = [
                    ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
                self.x11.XQueryTree.argtypes = [
                    ctypes.c_void_p, ctypes.c_ulong,
                    ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                    ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
                    ctypes.POINTER(ctypes.c_uint)]
                self.x11.XFlush.argtypes = [ctypes.c_void_p]
                self.atom_active = self.x11.XInternAtom(
                    self.dpy, b"_NET_ACTIVE_WINDOW", 0)
                self.atom_name = self.x11.XInternAtom(
                    self.dpy, b"_NET_WM_NAME", 0)
                self.atom_wmname = self.x11.XInternAtom(self.dpy, b"WM_NAME", 0)
                self.atom_client_list = self.x11.XInternAtom(
                    self.dpy, b"_NET_CLIENT_LIST", 0)
            self.game_wid = 0
            self.find_game_window()
            self.keys = {}
            for name, sym in (("w", 0x77), ("a", 0x61), ("s", 0x73), ("d", 0x64),
                              ("e", 0x65), ("q", 0x71), ("space", 0x20)):
                self.keys[name] = self.x11.XKeysymToKeycode(self.dpy, sym) if self.dpy else 0

    def _window_title(self, wid):
        name = self._window_name(wid, self.atom_wmname)
        if not name:
            name = self._window_name(wid, self.atom_name)
        return name

    def _is_game_wid(self, wid):
        return "project jade" in self._window_title(wid).lower()

    def _find_game_window_tree(self, wid, depth):
        if depth > 4:
            return 0
        if wid != self.root and self._is_game_wid(wid):
            return wid
        root_ret = ctypes.c_ulong()
        parent = ctypes.c_ulong()
        children = ctypes.POINTER(ctypes.c_ulong)()
        nchildren = ctypes.c_uint()
        rc = self.x11.XQueryTree(
            self.dpy, ctypes.c_ulong(wid), ctypes.byref(root_ret),
            ctypes.byref(parent), ctypes.byref(children), ctypes.byref(nchildren))
        if rc == 0 or not children:
            return 0
        try:
            for i in range(nchildren.value):
                r = self._find_game_window_tree(children[i], depth + 1)
                if r:
                    return r
        finally:
            self.x11.XFree(children)
        return 0

    def find_game_window(self):
        """Localiza a janela do jogo pelo titulo (top-level, _NET_CLIENT_LIST e reparentada)."""
        if IS_WIN:
            return bool(self.u32.FindWindowW(None, "Project Jade MMO"))
        if not self.dpy:
            return False
        # _NET_CLIENT_LIST cobre janelas gerenciadas pelo WM (inclui XWayland).
        if self.atom_client_list:
            data = ctypes.c_void_p()
            actual = ctypes.c_ulong()
            fmt = ctypes.c_int()
            nitems = ctypes.c_ulong()
            remain = ctypes.c_ulong()
            rc = self.x11.XGetWindowProperty(
                self.dpy, ctypes.c_ulong(self.root),
                ctypes.c_ulong(self.atom_client_list),
                0, 4096, 0, 0, ctypes.byref(actual), ctypes.byref(fmt),
                ctypes.byref(nitems), ctypes.byref(remain), ctypes.byref(data))
            if rc == 0 and data.value and nitems.value:
                try:
                    if fmt.value == 32:
                        arr = ctypes.cast(
                            data, ctypes.POINTER(ctypes.c_uint32 * nitems.value)).contents
                        for i in range(nitems.value):
                            wid = int(arr[i])
                            if wid and self._is_game_wid(wid):
                                self.game_wid = wid
                                return True
                    else:
                        arr = ctypes.cast(
                            data, ctypes.POINTER(ctypes.c_ulong * nitems.value)).contents
                        for i in range(nitems.value):
                            wid = int(arr[i])
                            if wid and self._is_game_wid(wid):
                                self.game_wid = wid
                                return True
                finally:
                    self.x11.XFree(data)
        found = self._find_game_window_tree(self.root, 0)
        if found:
            self.game_wid = found
            return True
        return False

    def focus_game(self):
        """Leva o foco para o jogo antes de enviar qualquer comando."""
        if IS_WIN:
            hwnd = self.u32.FindWindowW(None, "Project Jade MMO")
            if not hwnd:
                return False
            self.u32.SetForegroundWindow(hwnd)
            return self.is_game_focused()
        if not self.dpy:
            return False
        if not self.game_wid and not self.find_game_window():
            return False
        self.x11.XSetInputFocus(
            self.dpy, ctypes.c_ulong(self.game_wid), 1, 0)
        self.x11.XFlush(self.dpy)
        if self.is_game_focused():
            return True
        # Janela pode ter sido reparentada/recriada (comum no XWayland).
        self.game_wid = 0
        if self.find_game_window():
            self.x11.XSetInputFocus(
                self.dpy, ctypes.c_ulong(self.game_wid), 1, 0)
            self.x11.XFlush(self.dpy)
        return self.is_game_focused()

    def _window_name(self, wid, atom):
        data = ctypes.c_void_p()
        actual = ctypes.c_ulong()
        fmt = ctypes.c_int()
        nitems = ctypes.c_ulong()
        remain = ctypes.c_ulong()
        rc = self.x11.XGetWindowProperty(
            self.dpy, ctypes.c_ulong(wid), ctypes.c_ulong(atom),
            0, 256, 0, 0, ctypes.byref(actual), ctypes.byref(fmt),
            ctypes.byref(nitems), ctypes.byref(remain), ctypes.byref(data))
        if rc != 0 or not data.value:
            return ""
        try:
            raw = ctypes.string_at(data.value, nitems.value)
        finally:
            self.x11.XFree(data)
        return raw.decode("utf-8", "replace")

    def is_game_focused(self):
        """So permite teclado/mouse quando a janela do jogo esta em foco."""
        if IS_WIN:
            try:
                hwnd = self.u32.GetForegroundWindow()
                if not hwnd:
                    return False
                n = self.u32.GetWindowTextLengthW(hwnd)
                if n <= 0:
                    return False
                buf = ctypes.create_unicode_buffer(n + 1)
                self.u32.GetWindowTextW(hwnd, buf, n + 1)
                return "project jade" in buf.value.lower()
            except Exception:
                return False
        if not self.dpy:
            return False
        if not self.game_wid and not self.find_game_window():
            return False
        focus = ctypes.c_ulong()
        revert = ctypes.c_int()
        self.x11.XGetInputFocus(self.dpy, ctypes.byref(focus), ctypes.byref(revert))
        return focus.value == self.game_wid

    def key(self, name, down):
        if IS_WIN:
            vk = self.keys.get(name, 0)
            if vk:
                self.u32.keybd_event(vk, 0, 0 if down else 2, 0)
            return
        kc = self.keys.get(name, 0)
        if kc and self.dpy:
            self.xtst.XTestFakeKeyEvent(self.dpy, kc, 1 if down else 0, 0)
            self.x11.XFlush(self.dpy)

    def set_keys(self, names):
        names = set(names)
        for k in list(self.held - names):
            self.key(k, False)
        for k in list(names - self.held):
            self.key(k, True)
        self.held = names

    def tap(self, name):
        self.key(name, True)
        time.sleep(0.06)
        self.key(name, False)

    def mouse(self, down, button="right"):
        if IS_WIN:
            if button == "left":
                flag = 0x0002 if down else 0x0004
            else:
                flag = 0x0008 if down else 0x0010
            self.u32.mouse_event(flag, 0, 0, 0, 0)
            return
        if self.dpy:
            num = 1 if button == "left" else 3
            self.xtst.XTestFakeButtonEvent(self.dpy, num, 1 if down else 0, 0)
            self.x11.XFlush(self.dpy)

    def move(self, x, y):
        if IS_WIN:
            self.u32.SetCursorPos(int(x), int(y))
            return
        if self.dpy:
            self.xtst.XTestFakeMotionEvent(self.dpy, -1, int(x), int(y), 0)
            self.x11.XFlush(self.dpy)

    def release_all(self):
        self.set_keys([])
        self.mouse(False, "left")
        self.mouse(False, "right")


class FarmBot:
    def __init__(self):
        self.enabled = False
        self.input = None
        self.thread = None
        self.last_e = 0.0
        self.last_q = 0.0
        self.last_log = 0.0
        self.max_hp = 0.0
        self.last_xp = -1.0
        self.kills = 0
        self.forward = (0.707, 0.707)   # W: camera a 45 graus no login
        self.right = (0.707, -0.707)
        self.calibrated = False
        self.button_down = False
        self.attack_start = 0.0
        self.last_reclick = 0.0
        self.last_calib_check = 0.0
        self.last_pos = None
        self.focus_warned = False
        # Ponto onde o bot foi ligado: centro do raio de atuacao.
        self.home = None
        # Prioridade de alvo: dano recebido acumulado por mob (netId).
        self.aggro = {}
        self.prev_hp = None
        # Morte: volta ao ponto de ativacao em vez de desligar.
        self.returning = False
        self.return_started = 0.0
        self.seen_alive = False
        self.death_confirm = 0
        # Coleta de itens.
        self.last_pickup_try = 0.0
        self.pickup_tries = {}
        self.loot_spot = None
        self.loot_spot_started = 0.0
        self.attack_button = ATTACK_BUTTON
        # Anti-travamento.
        self.nav_goal = None
        self.nav_best_dist = None
        self.nav_no_progress_since = 0.0
        self.stuck_pos = None
        self.stuck_pos_since = 0.0
        self.unstuck_until = 0.0
        self.unstuck_phase = 0
        self._unstuck_jump_t = 0.0
        self.detour_target = None
        self.detour_until = 0.0
        # Metricas de sessao.
        self.session_start = 0.0
        self.xp_start = None
        self.xp_now = None
        self.items_sent = 0
        self.pickup_fails = 0
        self.time_outside_radius = 0.0
        self._metrics_last_t = 0.0
        self._metrics_flush_t = 0.0
        self.metrics_path = os.path.join(USERDIR, "metrics.csv")

    def toggle(self):
        self.stop() if self.enabled else self.start()

    def start(self):
        if self.enabled:
            return
        self.enabled = True
        if self.input is None:
            self.input = Input()
        now = time.monotonic()
        self.last_e = now - E_INTERVAL + 0.5
        self.last_q = 0.0
        self.last_log = 0.0
        self.last_xp = -1.0
        self.kills = 0
        self.focus_warned = False
        self.session_start = now
        self.xp_start = None
        self.xp_now = None
        self.items_sent = 0
        self.pickup_fails = 0
        self.time_outside_radius = 0.0
        self._metrics_last_t = now
        self._metrics_flush_t = now
        self.home = None
        self.aggro = {}
        self.prev_hp = None
        self.nav_goal = None
        self.nav_best_dist = None
        self.nav_no_progress_since = 0.0
        self.stuck_pos = None
        self.stuck_pos_since = 0.0
        self.unstuck_until = 0.0
        self.unstuck_phase = 0
        self._unstuck_jump_t = 0.0
        self.detour_target = None
        self.detour_until = 0.0
        self.returning = False
        self.seen_alive = False
        self.death_confirm = 0
        self.pickup_tries = {}
        self.loot_spot = None
        self.loot_spot_started = 0.0
        self.thread = threading.Thread(target=self.loop, name="jade-farm-bot", daemon=True)
        self.thread.start()
        log("ligado: F9 desliga | E a cada %.1fs | Q com <=%.0f%% de vida | "
            "raio %.0fm | ataque %s | coleta %s" %
            (E_INTERVAL, Q_HP_PERCENT, FARM_RADIUS,
             "esquerdo" if self.attack_button == "left" else "direito",
             "ligada" if COLLECT else "desligada"))

    def stop(self):
        if not self.enabled:
            return
        self.enabled = False
        if self.input:
            self.input.release_all()
        self.button_down = False
        try:
            self._flush_metrics(force=True)
        except Exception:
            pass
        log("desligado (teclas e botao do mouse liberados)")

    def calibrate(self):
        """Descobre a direcao da tecla W no mundo comparando posicoes."""
        before = read_state()
        self.input.set_keys(["w"])
        time.sleep(CALIBRATE_SECONDS)
        self.input.set_keys([])
        after = read_state()
        dx = after.get("px", 0.0) - before.get("px", 0.0)
        dz = after.get("pz", 0.0) - before.get("pz", 0.0)
        norm = math.hypot(dx, dz)
        if norm > 0.5:
            fx, fz = dx / norm, dz / norm
            self.forward = (fx, fz)
            self.right = (fz, -fx)
            self.calibrated = True
            log("calibrado: W=(%.2f,%.2f) D=(%.2f,%.2f)" %
                (fx, fz, self.right[0], self.right[1]))
        else:
            log("calibracao falhou; usando direcao padrao")

    def clear_nav(self):
        self.nav_goal = None
        self.nav_best_dist = None
        self.nav_no_progress_since = 0.0
        self.stuck_pos = None
        self.stuck_pos_since = 0.0
        self.detour_target = None
        self.detour_until = 0.0

    def _do_unstuck(self, now):
        # Sequencia: recua/strafe/pula para sair de parede.
        phase = self.unstuck_phase % 6
        if phase == 0:
            keys = ["s", "a"]
        elif phase == 1:
            keys = ["s", "d"]
        elif phase == 2:
            keys = ["s"]
        elif phase == 3:
            keys = ["a", "w"]
        elif phase == 4:
            keys = ["d", "w"]
        else:
            keys = ["w"]
        self.input.set_keys(keys)
        # Pulo ocasional pode ajudar a destravar em terreno/obstaculo.
        if phase in (0, 1, 2, 5) and now - self._unstuck_jump_t > 0.6:
            self.input.tap("space")
            self._unstuck_jump_t = now
        if now >= self.unstuck_until:
            self.unstuck_phase = (self.unstuck_phase + 1) % 6
            self.unstuck_until = 0.0
            self.nav_no_progress_since = now
            self.nav_best_dist = None
            self.stuck_pos = None
            self.stuck_pos_since = now
            self.calibrated = False
            log("unstuck: tentando nova direcao")

    def move_toward(self, px, pz, mx, mz, now=None):
        if now is None:
            now = time.monotonic()
        dx, dz = mx - px, mz - pz
        n = math.hypot(dx, dz)
        if n < 0.001:
            self.input.set_keys([])
            self.clear_nav()
            return

        if UNSTUCK:
            goal = (round(mx, 1), round(mz, 1))
            if self.nav_goal != goal:
                self.nav_goal = goal
                self.nav_best_dist = n
                self.nav_no_progress_since = now
                self.stuck_pos = (px, pz)
                self.stuck_pos_since = now
            if self.nav_best_dist is None or n < self.nav_best_dist - 0.4:
                self.nav_best_dist = n
                self.nav_no_progress_since = now
            if self.stuck_pos is None:
                self.stuck_pos = (px, pz)
                self.stuck_pos_since = now
            elif self._dist(px, pz, self.stuck_pos[0], self.stuck_pos[1]) > 0.3:
                self.stuck_pos = (px, pz)
                self.stuck_pos_since = now
            if self.unstuck_until > now:
                self._do_unstuck(now)
                return
            no_goal_progress = now - self.nav_no_progress_since >= max(1.0, UNSTUCK_SECONDS)
            no_pos_progress = now - self.stuck_pos_since >= max(1.0, UNSTUCK_SECONDS)
            if (no_goal_progress or no_pos_progress) and not (
                    self.detour_target and now < self.detour_until):
                self.unstuck_until = now + 1.8
                reason = "distancia ao destino" if no_goal_progress else "posicao"
                log("preso detectado (%s sem progresso por %.1fs); tentando destravar" %
                    (reason, max(now - self.nav_no_progress_since,
                                 now - self.stuck_pos_since)))
                # Cria desvio lateral para contornar parede/obstaculo.
                side = 1.0 if (self.unstuck_phase % 2 == 0) else -1.0
                pdx, pdz = -dz / n, dx / n  # perpendicular
                detour_dist = 6.0
                bx, bz = -dx / n, -dz / n  # um pouco para tras
                self.detour_target = (px + pdx * detour_dist * side + bx * 2.0,
                                      pz + pdz * detour_dist * side + bz * 2.0)
                self.detour_until = now + 5.0
                self._do_unstuck(now)
                return

        goal_mx, goal_mz = mx, mz
        if self.detour_target and now < self.detour_until:
            goal_mx, goal_mz = self.detour_target
            if self._dist(px, pz, goal_mx, goal_mz) < 1.5:
                self.detour_target = None
                self.detour_until = 0.0
                goal_mx, goal_mz = mx, mz
        elif self.detour_target:
            self.detour_target = None
            self.detour_until = 0.0

        gdx, gdz = goal_mx - px, goal_mz - pz
        gn = math.hypot(gdx, gdz)
        if gn < 0.001:
            self.input.set_keys([])
            self.clear_nav()
            return
        ux, uz = gdx / gn, gdz / gn
        fx, fz = self.forward
        rx, rz = self.right
        f = ux * fx + uz * fz
        r = ux * rx + uz * rz
        keys = []
        if f > 0.25:
            keys.append("w")
        elif f < -0.25:
            keys.append("s")
        if r > 0.25 and abs(r) > abs(f) * 0.45:
            keys.append("d")
        elif r < -0.25 and abs(r) > abs(f) * 0.45:
            keys.append("a")
        if not keys:
            keys = ["w"] if f >= 0 else ["s"]
        self.input.set_keys(keys)

    @staticmethod
    def _dist(ax, az, bx, bz):
        return math.hypot(ax - bx, az - bz)

    @staticmethod
    def _mkey(mob):
        ident = mob.get("id", "0")
        if ident and ident != "0":
            return ident
        return "p%.0f:%.0f" % (mob["x"], mob["z"])

    def _home_ok(self, x, z):
        if FARM_RADIUS <= 0 or not self.home:
            return True
        return self._dist(x, z, self.home[0], self.home[1]) <= FARM_RADIUS

    def _match_item(self, name):
        if not COLLECT_ITEMS:
            return True
        low = name.lower()
        return any(token in low for token in COLLECT_ITEMS)

    def _update_aggro(self, mobs, hp, px, pz):
        """Atribui a queda de vida ao mob que esta atacando o jogador."""
        if (self.prev_hp is not None and hp > 0 and self.prev_hp > 0
                and hp < self.prev_hp):
            loss = self.prev_hp - hp
            cands = [m for m in mobs if m["hp"] > 0 and m["target"] == 1]
            if not cands:
                cands = [m for m in mobs if m["hp"] > 0
                         and self._dist(m["x"], m["z"], px, pz) <= 10.0]
            if cands:
                who = min(cands, key=lambda m: self._dist(m["x"], m["z"], px, pz))
                key = self._mkey(who)
                self.aggro[key] = self.aggro.get(key, 0.0) + loss
        alive = {self._mkey(m) for m in mobs if m["hp"] > 0}
        for key in list(self.aggro):
            if key not in alive:
                del self.aggro[key]
            else:
                self.aggro[key] *= 0.995
        self.prev_hp = hp

    def _pick_target(self, mobs, px, pz):
        """Maior dano causado ao jogador; empate/desconhecido = mais perto."""
        cands = [m for m in mobs if m["hp"] > 0 and self._home_ok(m["x"], m["z"])]
        if not cands:
            return None
        return min(cands, key=lambda m: (
            -self.aggro.get(self._mkey(m), 0.0),
            self._dist(m["x"], m["z"], px, pz)))

    def _release_attack(self, reason=""):
        if self.button_down:
            self.input.mouse(False, self.attack_button)
            self.button_down = False
            if reason:
                log(reason)

    def _try_pickup(self, drop, now):
        tries = self.pickup_tries.get(drop["id"], 0)
        delay = 0.6 + min(tries, 6) * 0.4  # backoff leve
        if now - self.last_pickup_try < delay:
            return
        self.last_pickup_try = now
        if send_pickup(drop["id"]):
            tries += 1
            self.pickup_tries[drop["id"]] = tries
            self.items_sent += 1
            if tries >= PICKUP_ATTEMPTS:
                self.pickup_fails += 1
            if tries == 1:
                log("coletando: %s" % drop["name"])

    def _loot_step(self, st, px, pz, now):
        """Caminha ate um drop e pede a coleta. Retorna True se esta coletando."""
        if not COLLECT:
            return False
        drops = [d for d in read_drops(st) if self._match_item(d["name"])]
        live_ids = {d["id"] for d in drops}
        for did in list(self.pickup_tries):
            if did not in live_ids:
                del self.pickup_tries[did]
        if not drops:
            self.loot_spot = None
            return False
        positioned = [
            d for d in drops
            if d["has"] and self._home_ok(d["x"], d["z"])
            and self.pickup_tries.get(d["id"], 0) < PICKUP_ATTEMPTS
        ]
        if positioned:
            def drop_score(d):
                dp = self._dist(d["x"], d["z"], px, pz)
                dh = self._dist(d["x"], d["z"], self.home[0], self.home[1]) if self.home else 0.0
                return dp + 0.15 * dh
            drop = min(positioned, key=drop_score)
            if self._dist(drop["x"], drop["z"], px, pz) > 1.7:
                self.move_toward(px, pz, drop["x"], drop["z"], now)
                return True
            self.input.set_keys([])
            self._try_pickup(drop, now)
            return True
        # Sem posicao conhecida: vai ao local de morte mais recente e tenta.
        unpositioned = [
            d for d in drops
            if not d["has"]
            and self.pickup_tries.get(d["id"], 0) < PICKUP_ATTEMPTS
        ]
        if not unpositioned:
            return False
        spots = [(x, z) for x, z, age in read_deaths(st)
                 if age <= LOOT_AGE_MS and self._home_ok(x, z)]
        if not spots:
            return False
        if self.loot_spot is None:
            self.loot_spot = min(spots, key=lambda s: self._dist(s[0], s[1], px, pz))
            self.loot_spot_started = now
        if now - self.loot_spot_started > 20.0:
            self.loot_spot = None
            self.loot_spot_started = 0.0
            return False
        sx, sz = self.loot_spot
        if self._dist(sx, sz, px, pz) > 1.7:
            self.move_toward(px, pz, sx, sz, now)
            return True
        self.input.set_keys([])
        drop = min(unpositioned,
                   key=lambda d: self.pickup_tries.get(d["id"], 0))
        self._try_pickup(drop, now)
        # Se todos os drops sem posicao ja esgotaram tentativas, reseta o spot.
        if all(self.pickup_tries.get(d["id"], 0) >= PICKUP_ATTEMPTS
               for d in unpositioned):
            self.loot_spot = None
            self.loot_spot_started = 0.0
        return True

    def _metrics_snapshot(self):
        elapsed = max(1.0, time.monotonic() - self.session_start) \
            if self.session_start else 1.0
        xp_gain = 0.0
        if self.xp_start is not None and self.xp_now is not None:
            xp_gain = max(0.0, self.xp_now - self.xp_start)
        hours = elapsed / 3600.0
        return {
            "elapsed_s": int(elapsed),
            "xp_gain": int(xp_gain),
            "xp_h": int(xp_gain / hours) if hours > 0 else 0,
            "kills": int(self.kills),
            "kills_h": round(self.kills / hours, 1) if hours > 0 else 0.0,
            "items_sent": int(self.items_sent),
            "pickup_fails": int(self.pickup_fails),
            "outside_s": int(self.time_outside_radius),
        }

    def _flush_metrics(self, force=False):
        now = time.monotonic()
        if not force and now - self._metrics_flush_t < 60.0:
            return
        self._metrics_flush_t = now
        snap = self._metrics_snapshot()
        line = (time.strftime("%Y-%m-%dT%H:%M:%S"),) + tuple(
            snap[k] for k in ("elapsed_s", "xp_gain", "xp_h", "kills",
                              "kills_h", "items_sent", "pickup_fails",
                              "outside_s"))
        try:
            os.makedirs(os.path.dirname(self.metrics_path), exist_ok=True)
            new = not os.path.exists(self.metrics_path)
            with open(self.metrics_path, "a", encoding="utf-8") as fh:
                if new:
                    fh.write("ts,elapsed_s,xp_gain,xp_h,kills,kills_h,"
                             "items_sent,pickup_fails,outside_s\n")
                fh.write(",".join(str(v) for v in line) + "\n")
        except OSError:
            pass
        if force or now - getattr(self, "_metrics_log_t", 0.0) >= 60.0:
            self._metrics_log_t = now
            log("metricas: xp/h=%s kills/h=%.1f itens=%d falhas=%d fora_raio=%ds" %
                (snap["xp_h"], snap["kills_h"], snap["items_sent"],
                 snap["pickup_fails"], snap["outside_s"]))

    def loop(self):
        while self.enabled:
            try:
                now = time.monotonic()
                if maybe_reload_settings():
                    self.attack_button = ATTACK_BUTTON
                st = read_state()
                if st.get("ok") != 1.0:
                    # O detector reescreve o arquivo; ignora leitura parcial.
                    time.sleep(0.12)
                    continue
                # Nao atrapalha o uso normal do PC: por padrao, so envia comandos
                # quando a janela do jogo ja esta em foco.
                if not self.input.is_game_focused():
                    if AUTO_FOCUS:
                        self.input.focus_game()
                if not self.input.is_game_focused():
                    if not self.focus_warned:
                        log("jogo fora de foco; comandos pausados (sem roubar foco)")
                        self.focus_warned = True
                    self.input.release_all()
                    self.button_down = False
                    time.sleep(0.2)
                    continue
                self.focus_warned = False

                hp = st.get("hp", 0.0)
                xp = st.get("xp2", st.get("xp", -1.0))
                px, pz = st.get("px", 0.0), st.get("pz", 0.0)
                dt = max(0.0, min(1.0, now - getattr(self, "_metrics_last_t", now)))
                self._metrics_last_t = now
                reported_max = st.get("maxhp", 0.0) or 0.0
                if reported_max > self.max_hp:
                    self.max_hp = reported_max
                if hp > self.max_hp:
                    self.max_hp = hp
                if self.home is None and (px or pz):
                    self.home = (px, pz)
                    log("ponto de ativacao: (%.1f, %.1f) | raio %.0fm" %
                        (px, pz, FARM_RADIUS))
                if self.home and FARM_RADIUS > 0 and self._dist(
                        px, pz, self.home[0], self.home[1]) > FARM_RADIUS:
                    self.time_outside_radius += dt

                if xp >= 0:
                    if self.xp_start is None:
                        self.xp_start = xp
                    self.xp_now = xp
                if self.last_xp >= 0 and xp >= 0 and xp > self.last_xp:
                    self.kills += 1
                    log("XP subiu: %.0f -> %.0f (mortes detectadas=%d)" %
                        (self.last_xp, xp, self.kills))
                if xp >= 0:
                    self.last_xp = xp

                # Morte real do jogador (confirma em varias leituras para nao
                # confundir com o jogo ainda carregando ou com estado velho).
                if hp > 0:
                    self.seen_alive = True
                self.death_confirm = self.death_confirm + 1 if (
                    self.seen_alive and hp <= 0) else 0
                if self.seen_alive and hp <= 0 and self.death_confirm >= 2:
                    if not RETURN_ON_DEATH:
                        log("jogador morreu; bot desligado automaticamente")
                        self.stop()
                        return
                    if not self.returning:
                        log("jogador morreu; aguardando respawn para voltar ao "
                            "ponto de ativacao")
                        self.returning = True
                        self.return_started = now
                        self.aggro = {}
                        self.prev_hp = 0
                        self.loot_spot = None
                        self.loot_spot_started = 0.0
                        self.calibrated = False
                        self.clear_nav()
                    self.input.release_all()
                    self.button_down = False
                    time.sleep(0.25)
                    continue

                if self.returning and hp > 0:
                    if self.home is None:
                        self.returning = False
                    else:
                        back = self._dist(px, pz, self.home[0], self.home[1])
                        if back <= max(2.0, APPROACH_RANGE):
                            self.returning = False
                            self.aggro = {}
                            self.clear_nav()
                            log("de volta ao ponto de ativacao; retomando o farm")
                        elif now - self.return_started > RETURN_TIMEOUT:
                            self.returning = False
                            self.aggro = {}
                            self.clear_nav()
                            log("nao consegui voltar ao ponto de ativacao em %.0fs; "
                                "retomando daqui" % RETURN_TIMEOUT)
                        else:
                            self._release_attack()
                            if not self.calibrated:
                                self.calibrate()
                            self.move_toward(px, pz, self.home[0], self.home[1], now)
                            self.prev_hp = hp
                            time.sleep(0.12)
                            continue

                if not self.calibrated:
                    self.calibrate()
                    continue

                # Q: pocao/cura quando a vida cai pela metade do maximo observado.
                if self.max_hp > 0 and hp <= self.max_hp * Q_HP_PERCENT / 100.0 \
                        and now - self.last_q >= Q_COOLDOWN:
                    self.input.tap("q")
                    self.last_q = now
                    log("Q apertado: vida %.0f/%.0f" % (hp, self.max_hp))

                # Nao sai do raio de atuacao em volta do ponto de ativacao.
                if (self.home is not None and FARM_RADIUS > 0 and
                        self._dist(px, pz, self.home[0], self.home[1]) > FARM_RADIUS + 1.0):
                    self._release_attack()
                    self.input.set_keys([])
                    self.move_toward(px, pz, self.home[0], self.home[1], now)
                    time.sleep(0.12)
                    continue

                mobs = read_mobs(st)
                self._update_aggro(mobs, hp, px, pz)
                target = self._pick_target(mobs, px, pz)
                found = 1 if target else 0
                dist2 = ((target["x"] - px) ** 2 + (target["z"] - pz) ** 2) \
                    if target else -1.0

                if target and dist2 <= APPROACH_RANGE ** 2:
                    # Perto do alvo: solta o movimento e segura o botao de ataque.
                    self.input.set_keys([])
                    self.clear_nav()
                    cx, cy = self.input.center
                    if not self.button_down:
                        self.input.move(cx, cy)
                        self.input.mouse(True, self.attack_button)
                        self.button_down = True
                        self.attack_start = now
                        self.last_reclick = now
                        log("atacando %s (dist=%.1f)" %
                            (self._mkey(target), math.sqrt(dist2)))
                    if SWEEP:
                        a = (now - self.attack_start) * 4.0
                        self.input.move(cx + int(45 * math.cos(a)),
                                        cy + int(25 * math.sin(a)))
                    if RECLICK and now - self.last_reclick >= 2.0:
                        self.input.mouse(False, self.attack_button)
                        time.sleep(0.05)
                        self.input.mouse(True, self.attack_button)
                        self.last_reclick = now
                elif target:
                    # Longe do alvo: caminha ate ele.
                    self._release_attack("soltei o botao para caminhar")
                    self.move_toward(px, pz, target["x"], target["z"], now)
                    if now - self.last_e >= E_INTERVAL:
                        self.input.tap("e")
                        self.last_e = now
                        log("E apertado (a cada %.1fs)" % E_INTERVAL)
                else:
                    # Sem alvo no raio: coleta itens no chao, mas prioriza defesa.
                    self._release_attack()
                    threatened = any(
                        m["hp"] > 0 and m["target"] == 1
                        and self._home_ok(m["x"], m["z"]) for m in mobs)
                    if threatened or not self._loot_step(st, px, pz, now):
                        self.input.set_keys([])
                        self.clear_nav()
                    if now - self.last_e >= E_INTERVAL:
                        self.input.tap("e")
                        self.last_e = now
                        log("E apertado (a cada %.1fs)" % E_INTERVAL)

                # Recalibra se o jogador nao andou (camera pode ter girado).
                if now - self.last_calib_check > 4.0:
                    if self.last_pos and target and dist2 > APPROACH_RANGE ** 2:
                        moved = self._dist(px, pz, self.last_pos[0], self.last_pos[1])
                        if moved < 0.5:
                            log("jogador parado; recalibrando direcao")
                            self.calibrate()
                    self.last_pos = (px, pz)
                    self.last_calib_check = now

                if now - self.last_log >= 8:
                    top = max(self.aggro.items(), key=lambda kv: kv[1])[0] \
                        if self.aggro else "-"
                    log("rodando: hp=%.0f/%.0f xp=%.0f mobs=%d alvo=%s dist=%.1f "
                        "prioridade=%s mortes=%d" %
                        (hp, self.max_hp, xp, len(mobs),
                         self._mkey(target) if target else "-",
                         math.sqrt(dist2) if dist2 >= 0 else -1.0,
                         top, self.kills))
                    self.last_log = now
                self._flush_metrics()
            except Exception as exc:
                log("erro: %r" % (exc,))
            time.sleep(0.12)
