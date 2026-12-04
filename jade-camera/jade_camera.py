#!/usr/bin/env python3
"""Camera em primeira pessoa - Project Jade v0.48 (somente cliente, local).

Nao ha arquivo de configuracao: todos os valores sao fixos neste arquivo.
A ferramenta so faz duas coisas:
  1) cenas Unity: camera de jogo em perspectiva, olho na altura da cabeca;
  2) GameAssembly.dll: code cave curto que aplica o yaw do mouse no rig e no
     player (o personagem olha para onde o mouse aponta).

Nada e enviado pela rede. Nenhum servidor e alterado.

No Linux ha tambem o comando ``arrow``: um overlay X11 com uma seta que
aponta para o mob mais proximo (usa o state do jade-bot + o yaw do mouse).
"""

from __future__ import annotations

import glob
import hashlib
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import time
import select, signal, subprocess
from Xlib import display
from Xlib.ext import xinput

# ---------------------------------------------------------------------------
# Valores fixos da camera (nao dependem de .ini)
# ---------------------------------------------------------------------------
FOV = 75.0
NEAR = 0.05
FAR = 1000.0
HEAD_Y = 2.0           # altura da camera (afastada para tras/mais alta)
EYE_Z = -8.0           # recuo da camera em relacao ao pivo (mais para tras)
PITCH_DEG = 20.0       # inclinacao vertical (positivo = olhar para baixo)
YAW_DEG = 0.0          # giro horizontal base (mouse soma por cima)
YAW_FILE_NAME = "jade_mouse_yaw.bin"   # s,c escritos pelo mouse_look.py
YAW_SENSITIVITY = 0.15  # graus por pixel de mouse
YAW_FILE_BYTES = 8     # 2 floats: s, c (yaw do mouse)

BACKUP_SUFFIX = ".precamera"
STATE_NAME = "camera_state.json"
APP_NAME = "jade-camera"
GAME_EXE = "Project Jade MMO.exe"
DLL_NAME = "GameAssembly.dll"
MODE_FILE = "jade_camera_mode.txt"

ORIGINAL_DLL_SHA256 = (
    "e8f57323b22f403a75c21d6eb5d8bb9228f6093629d40eb95ce191b3ad285b45"
)

IMAGE_BASE = 0x180000000
TEXT_DELTA = 0xC00
IL2CPP_DELTA = 0x1800

# Chamada final a Transform.set_position em IsoCameraRigFollow.LateUpdate.
SITE_VA = 0x180431251
SITE_FILE = SITE_VA - IMAGE_BASE - IL2CPP_DELTA
SITE_ORIGINAL = bytes.fromhex("e83a18ce01")

SET_POSITION_RVA = 0x2112A90
GET_ROTATION_RVA = 0x2112070
SET_ROTATION_RVA = 0x2112B70
QUAT_MUL_RVA = 0x20F0740

# Trampoline no fim do .text e cave grande em .data executavel.
CAVE_RVA = 0x41E240
CAVE_FILE = CAVE_RVA - TEXT_DELTA
DATA_DELTA = 0x2600
HELPER_FILE = 0x03337200
HELPER_RVA = HELPER_FILE + DATA_DELTA
HELPER_VA = IMAGE_BASE + HELPER_RVA
HELPER_DATA_BASE = 0x600
HELPER_LIMIT = 0xD50
DATA_SECTION_CHARS_OFF = 0x2C4

# IATs existentes no DLL original
IAT_CREATE_FILE_W = 0x027863C8
IAT_SET_FILE_POINTER = 0x02786300
IAT_READ_FILE = 0x02786370

# Offsets dentro da area de dados do helper
D_FIXED_S = 0x600
D_FIXED_C = 0x604
D_S_C = 0x608
D_HANDLE = 0x610
D_READ = 0x618
D_PATH = 0x620
DATA_CHARS_ORIGINAL = 0xC0000040
DATA_CHARS_PATCHED = 0xE0000060

# Assinatura da camera de jogo nas cenas.
CAMERA_NEAR_ORTHO = -20.0
CAMERA_DEPTH = -1.0


def log(msg=""):
    print(msg, flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _version_key(path):
    m = re.search(r"v(\d+(?:\.\d+)+)", path)
    return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)


def find_data_dir():
    explicit = os.environ.get("JADE_DATA_DIR")
    if explicit and os.path.isdir(explicit):
        return explicit
    if sys.platform == "win32":
        roots = [
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                         "Project Jade", "Game"),
            os.path.join(os.environ.get("ProgramFiles(x86)",
                                        r"C:\Program Files (x86)"),
                         "Project Jade", "Game"),
            r"C:\Project Jade\Game",
        ]
    else:
        wine = os.environ.get("WINEPREFIX", os.path.expanduser("~/.wine"))
        roots = [os.path.join(wine, "drive_c", "Project Jade", "Game")]
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for cur, _, files in os.walk(root):
            if "Project Jade MMO_Data" in files or \
                    "Project Jade MMO_Data" in os.listdir(cur):
                candidate = os.path.join(cur, "Project Jade MMO_Data")
                if os.path.isdir(candidate):
                    found.append(candidate)
    if not found:
        return ""
    found.sort(key=lambda p: (_version_key(p), os.path.getmtime(p)))
    return found[-1]


def state_path():
    base = os.path.join(os.path.expanduser("~"), "." + APP_NAME)
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, STATE_NAME)


def load_state():
    p = state_path()
    if not os.path.isfile(p):
        return {"version": 1, "files": {}}
    try:
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        data.setdefault("files", {})
        return data
    except Exception as exc:
        log("AVISO: nao foi possivel ler %s: %s" % (p, exc))
        return {"version": 1, "files": {}}


def save_state(state):
    tmp = state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, state_path())


def game_running():
    if sys.platform == "win32":
        out = subprocess.check_output(
            ["tasklist", "/NH"], text=True, stderr=subprocess.DEVNULL)
        return GAME_EXE in out or "UnityCrashHandler64.exe" in out
    out = subprocess.check_output(["ps", "-eo", "comm="], text=True,
                                  stderr=subprocess.DEVNULL)
    for line in out.splitlines():
        name = line.strip()
        if name.startswith("Project Jade MM") or \
                name.startswith("UnityCrashHandl"):
            return True
    return False


def close_games():
    found = []
    if sys.platform == "win32":
        for name in (GAME_EXE, "UnityCrashHandler64.exe"):
            subprocess.call(["taskkill", "/F", "/IM", name],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            found.append(name)
    else:
        out = subprocess.check_output(["ps", "-eo", "pid=,comm="], text=True,
                                      stderr=subprocess.DEVNULL)
        pids = []
        for line in out.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) != 2:
                continue
            name = parts[1]
            if name.startswith("Project Jade MM") or \
                    name.startswith("UnityCrashHandl"):
                try:
                    pids.append(int(parts[0]))
                except ValueError:
                    continue
                found.append(name)
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    deadline = time.time() + 6
    while time.time() < deadline and game_running():
        time.sleep(0.25)
    return found


def _pitch_quaternion():
    rad = math.radians(PITCH_DEG) * 0.5
    return struct.pack("<4f", math.sin(rad), 0.0, 0.0, math.cos(rad))


def windows_path(unix_path):
    """Converte o caminho do arquivo de yaw para o formato aceito pelo Wine."""
    prefix = os.path.join(os.path.expanduser("~"), ".wine", "drive_c")
    if unix_path.startswith(prefix + os.sep):
        rest = unix_path[len(prefix) + 1:]
    else:
        rest = unix_path.lstrip(os.sep)
        return "Z:\\" + rest.replace("/", "\\")
    return "C:" + "\\" + rest.replace("/", "\\")


def yaw_floats(degrees):
    """Devolve (s, c) = (sin(ang/2), cos(ang/2)) para o quaternion de yaw."""
    half = math.radians(degrees) * 0.5
    return math.sin(half), math.cos(half)


def write_yaw_file(path, degrees):
    s, c = yaw_floats(degrees)
    data = struct.pack("<2f", s, c)
    try:
        with open(path, "r+b", buffering=0) as fh:
            fh.seek(0)
            fh.write(data)
    except OSError:
        with open(path, "wb", buffering=0) as fh:
            fh.write(data)


def _disp(off):
    return struct.pack("<i", off)


def build_read_yaw(base_va):
    """Subrotina: le 2 floats (s,c) do arquivo; cai para os fixos se falhar."""
    b = bytearray()

    def emit(hexbytes):
        b.extend(bytes.fromhex(hexbytes))

    def disp(off):
        b.extend(_disp(off))

    def iat_call(iat_rva):
        iat_va = IMAGE_BASE + iat_rva
        b.extend(bytes.fromhex("ff15"))
        b.extend(struct.pack("<i", iat_va - (base_va + len(b) + 4)))

    def patch8(pos, target):
        rel = target - (pos + 2)
        if not -128 <= rel <= 127:
            raise RuntimeError("salto rel8 fora do alcance: %d" % rel)
        b[pos + 1] = rel & 0xFF

    emit("4881ec38000000")             # sub rsp, 0x38
    emit("498b85"); disp(D_HANDLE)     # mov rax, [r13+handle]
    emit("4885c0")                     # test rax, rax
    j_open = len(b); emit("7500")      # jnz open_done

    # CreateFileW(caminho, GENERIC_READ, share, 0, OPEN_EXISTING, NORMAL, 0)
    emit("4c89e9")                     # mov rcx, r13
    emit("4881c1"); b.extend(struct.pack("<I", D_PATH))  # add rcx, path
    emit("48ba0000008000000000")       # movabs rdx, 0x80000000
    emit("49c7c003000000")             # mov r8, 3
    emit("4531c9")                     # xor r9d, r9d
    emit("48c744242003000000")         # mov [rsp+0x20], 3 (OPEN_EXISTING)
    emit("48c744242880000000")         # mov [rsp+0x28], 0x80
    emit("48c744243000000000")         # mov [rsp+0x30], 0
    iat_call(IAT_CREATE_FILE_W)
    emit("498985"); disp(D_HANDLE)     # mov [r13+handle], rax
    emit("4883f8ff")                   # cmp rax, -1
    j_fixed1 = len(b); emit("7400")    # je use_fixed

    open_done = len(b)
    patch8(j_open, open_done)
    # SetFilePointer(handle, 0, NULL, FILE_BEGIN)
    emit("4889c1")                     # mov rcx, rax
    emit("31d2")                       # xor edx, edx
    emit("4531c0")                     # xor r8d, r8d
    emit("4531c9")                     # xor r9d, r9d
    iat_call(IAT_SET_FILE_POINTER)

    # ReadFile(handle, &s_c, 8, &lido, 0)
    emit("498b8d"); disp(D_HANDLE)     # mov rcx, [r13+handle]
    emit("498d95"); disp(D_S_C)        # lea rdx, [r13+s_c]
    emit("41b808000000")               # mov r8d, 8
    emit("4d8d8d"); disp(D_READ)       # lea r9, [r13+lido]
    emit("48c744242000000000")         # mov [rsp+0x20], 0
    iat_call(IAT_READ_FILE)
    emit("4183bd"); disp(D_READ); b.append(8)   # cmp dword [r13+lido], 8
    j_fixed2 = len(b); emit("7500")    # jne use_fixed
    j_done = len(b); emit("eb00")      # jmp done

    use_fixed = len(b)
    patch8(j_fixed1, use_fixed)
    patch8(j_fixed2, use_fixed)
    emit("418b85"); disp(D_FIXED_S)    # mov eax, [r13+s fixo]
    emit("418985"); disp(D_S_C)        # mov [r13+s_c], eax
    emit("418b85"); disp(D_FIXED_C)    # mov eax, [r13+c fixo]
    emit("418985"); disp(D_S_C + 4)    # mov [r13+s_c+4], eax

    done = len(b)
    patch8(j_done, done)
    emit("4881c438000000")             # add rsp, 0x38
    emit("c3")                         # ret
    return bytes(b)


def build_patch(yaw_path):
    """Devolve (site, trampoline, helper) com valores embutidos.

    O trampoline (em .text) chama o set_position original e depois o cave.
    O cave (em .data executavel) escreve o yaw do mouse na rotacao do rig
    e na rotacao do player (o personagem olha para onde o mouse aponta).
    Codigo montado com `as` e embutido aqui: nada e compilado em runtime.
    """
    cave_va = IMAGE_BASE + CAVE_RVA
    helper_va = HELPER_VA
    set_pos_va = IMAGE_BASE + SET_POSITION_RVA
    set_rot_va = IMAGE_BASE + SET_ROTATION_RVA
    read_yaw_offset = 0x120

    # --- trampoline em .text ------------------------------------------------
    tramp = bytearray()
    tramp.extend(bytes.fromhex("4154"))       # push r12
    tramp.extend(bytes.fromhex("4989cc"))     # mov r12, rcx (rig)
    tramp.extend(bytes.fromhex("4883ec20"))   # sub rsp, 0x20
    tramp.extend(b"\xe8")
    tramp.extend(struct.pack("<i", set_pos_va -
                             (cave_va + len(tramp) + 4)))
    tramp.extend(b"\xe8")
    tramp.extend(struct.pack("<i", helper_va - (cave_va + len(tramp) + 4)))
    tramp.extend(bytes.fromhex("4883c420"))   # add rsp, 0x20
    tramp.extend(bytes.fromhex("415c"))       # pop r12
    tramp.extend(bytes.fromhex("c3"))         # ret
    if len(tramp) > 0x1C0:
        raise RuntimeError("trampoline excedeu o .text: %d" % len(tramp))
    tramp.extend(b"\x00" * (0x1C0 - len(tramp)))

    # --- cave principal (comeca no helper) ---------------------------------
    # Le s,c; monta q=(0,s,0,c); aplica em [rbx+0x38] (player) e r12 (rig).
    code = bytearray(bytes.fromhex(
        "4881ec980000004c89ac24800000004c8d2d00000000e800000000"
        "c744243000000000c744243800000000"
        "418b850806000089442434418b850c0600008944243c"
        "488b4b384885c9740d488d5424304531c0e800000000"
        "4c89e1488d5424304531c0e800000000"
        "4c8bac24800000004881c498000000c3"
    ))
    if len(code) > read_yaw_offset:
        raise RuntimeError("cave principal excedeu a subrotina: %d" % len(code))
    # lea r13, [rip+disp] -> r13 = helper_va (ASLR-safe)
    struct.pack_into("<i", code, 0x12, -0x16)
    # call subrotina de leitura (helper+0x120)
    struct.pack_into("<i", code, 0x17,
                     (helper_va + read_yaw_offset) - (helper_va + 0x1B))
    # call Transform.set_rotation (player e rig)
    struct.pack_into("<i", code, 0x53,
                     set_rot_va - (helper_va + 0x57))
    struct.pack_into("<i", code, 0x63,
                     set_rot_va - (helper_va + 0x67))

    # --- monta o helper: codigo + subrotina + dados -------------------------
    helper = bytearray(code)
    helper.extend(b"\x00" * (read_yaw_offset - len(helper)))
    read_yaw = build_read_yaw(helper_va + read_yaw_offset)
    helper.extend(read_yaw)
    if len(helper) > HELPER_DATA_BASE:
        raise RuntimeError("subrotina excedeu a area de dados: %d" % len(helper))
    helper.extend(b"\x00" * (HELPER_DATA_BASE - len(helper)))

    s_fix, c_fix = yaw_floats(YAW_DEG)
    s_bits = struct.unpack("<I", struct.pack("<f", s_fix))[0]
    c_bits = struct.unpack("<I", struct.pack("<f", c_fix))[0]
    helper.extend(struct.pack("<2I", s_bits, c_bits))   # D_FIXED_S/C
    helper.extend(b"\x00" * (D_S_C - len(helper)))
    helper.extend(b"\x00" * YAW_FILE_BYTES)             # D_S_C (s,c lidos)
    helper.extend(b"\x00" * (D_HANDLE - len(helper)))
    helper.extend(b"\x00" * 8)                          # D_HANDLE
    helper.extend(b"\x00" * (D_PATH - len(helper)))
    path_utf16 = windows_path(yaw_path).encode("utf-16-le") + b"\x00\x00"
    helper.extend(path_utf16)
    if len(helper) > HELPER_LIMIT:
        raise RuntimeError("helper excedeu o limite: %d" % len(helper))

    site = b"\xe8" + struct.pack("<i", cave_va - (SITE_VA + 5))
    return site, bytes(tramp), bytes(helper)


def patched_dll_bytes(original, yaw_path):
    site, tramp, helper = build_patch(yaw_path)
    out = bytearray(original)
    if out[SITE_FILE:SITE_FILE + 5] != SITE_ORIGINAL:
        raise RuntimeError("site de patch do DLL nao corresponde ao original")
    if any(b != 0 for b in out[CAVE_FILE:CAVE_FILE + len(tramp)]):
        raise RuntimeError("code cave do .text nao esta vazio")
    if any(b != 0 for b in out[HELPER_FILE:HELPER_FILE + len(helper)]):
        raise RuntimeError("code cave do .data nao esta vazio")
    chars = struct.unpack_from("<I", out, DATA_SECTION_CHARS_OFF)[0]
    if chars != DATA_CHARS_ORIGINAL:
        raise RuntimeError("cabecalho de .data nao corresponde ao original")
    out[SITE_FILE:SITE_FILE + 5] = site
    out[CAVE_FILE:CAVE_FILE + len(tramp)] = tramp
    out[HELPER_FILE:HELPER_FILE + len(helper)] = helper
    struct.pack_into("<I", out, DATA_SECTION_CHARS_OFF, DATA_CHARS_PATCHED)
    return bytes(out)


def dll_is_patched(data):
    return data[SITE_FILE:SITE_FILE + 5] != SITE_ORIGINAL


def verify_integrity(original, patched, yaw_path):
    expected = patched_dll_bytes(original, yaw_path)
    if patched != expected:
        return False, "bytes diferentes do patch esperado"
    site, tramp, helper = build_patch(yaw_path)
    allowed = set(range(SITE_FILE, SITE_FILE + 5))
    allowed.update(range(CAVE_FILE, CAVE_FILE + len(tramp)))
    allowed.update(range(HELPER_FILE, HELPER_FILE + len(helper)))
    allowed.update(range(DATA_SECTION_CHARS_OFF, DATA_SECTION_CHARS_OFF + 4))
    changed = {i for i, (a, b) in enumerate(zip(original, patched)) if a != b}
    extras = changed - allowed
    if extras:
        return False, "%d bytes alterados fora das regioes esperadas" % len(extras)
    return True, "ok"


def preserved_markers(data):
    marks = {}
    off = 0x487A40
    marks["RefreshArmorMaterials=ret"] = bool(off < len(data) and
                                              data[off] == 0xC3)
    off = 0x5249EB
    marks["MaxPlayersPerIp=2"] = bool(off < len(data) and data[off] == 2)
    return marks


def _unitypy():
    try:
        import UnityPy
        return UnityPy
    except Exception as exc:
        raise RuntimeError("UnityPy nao instalado: %s" % exc)


def _save_assets(serialized_file, path):
    data = serialized_file.save()
    tmp = path + ".jade-camera-tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def _is_gameplay_camera(raw):
    if len(raw) < 140:
        return False
    ortho = struct.unpack_from("<i", raw, 128)[0]
    near = struct.unpack_from("<f", raw, 116)[0]
    far = struct.unpack_from("<f", raw, 120)[0]
    size = struct.unpack_from("<f", raw, 132)[0]
    depth = struct.unpack_from("<f", raw, 136)[0]
    if abs(depth - CAMERA_DEPTH) > 0.01 or \
            abs(far - 1000.0) > 0.01 or size < 7.0:
        return False
    original = (ortho == 1 and abs(near - CAMERA_NEAR_ORTHO) < 0.01)
    patched = (ortho == 0 and 0.0 < near < 1.0)
    return original or patched


def discover(data_dir):
    UnityPy = _unitypy()
    result = {}
    for path in sorted(glob.glob(os.path.join(data_dir, "level*"))):
        if not os.path.isfile(path) or path.endswith(BACKUP_SUFFIX):
            continue
        if not re.fullmatch(r"level\d+", os.path.basename(path)):
            continue
        try:
            env = UnityPy.load(path)
        except Exception:
            continue
        objects = list(env.objects)
        cameras = []
        transforms = {}
        for obj in objects:
            if obj.type.name == "Camera":
                raw = obj.get_raw_data()
                if _is_gameplay_camera(raw):
                    cameras.append((obj.path_id,
                                    struct.unpack_from("<i", raw, 4)[0]))
            elif obj.type.name == "Transform":
                raw = obj.get_raw_data()
                if len(raw) >= 44:
                    transforms[struct.unpack_from("<i", raw, 4)[0]] = obj.path_id
        pairs = []
        for cam_pid, go_pid in cameras:
            tr_pid = transforms.get(go_pid)
            if tr_pid is not None:
                pairs.append((cam_pid, tr_pid))
        if pairs:
            result[path] = pairs
    return result


def scene_is_patched(raw):
    ortho = struct.unpack_from("<i", raw, 128)[0]
    near = struct.unpack_from("<f", raw, 116)[0]
    return ortho == 0 and near > 0.0


def backup_file(path, state):
    backup = path + BACKUP_SUFFIX
    if not os.path.isfile(backup):
        shutil.copy2(path, backup)
        log("  backup: %s" % os.path.basename(backup))
    state["files"][path] = {
        "backup": backup,
        "original_sha256": sha256(backup),
    }


def restore_one(path, entry, dry_run):
    backup = entry.get("backup", path + BACKUP_SUFFIX)
    if not os.path.isfile(backup):
        return False, "sem backup (%s)" % backup
    want = entry.get("original_sha256")
    if want and sha256(backup) != want:
        return False, "backup alterado (hash divergente)"
    if dry_run:
        return True, "restauraria %s" % os.path.basename(path)
    tmp = path + ".jade-camera-restore"
    shutil.copy2(backup, tmp)
    os.replace(tmp, path)
    return True, "restaurado %s" % os.path.basename(path)


def check_paths(args):
    data_dir = args.data_dir or find_data_dir()
    if not data_dir or not os.path.isdir(data_dir):
        log("ERRO: Project Jade MMO_Data nao encontrado (use --data-dir).")
        return "", ""
    dll = os.path.join(os.path.dirname(data_dir), DLL_NAME)
    if not os.path.isfile(dll):
        log("ERRO: DLL nao encontrado: %s" % dll)
        return "", ""
    return data_dir, dll


def check_game(args):
    if not game_running():
        return True
    if not args.force_close:
        log("ERRO: jogo/UnityCrashHandler aberto. Feche-o ou use --force-close.")
        return False
    found = close_games()
    log("Processos fechados: %s" % (", ".join(found) or "nenhum"))
    if game_running():
        log("ERRO: ainda ha processo do jogo aberto; nada foi alterado.")
        return False
    return True


def cmd_apply(args):
    data_dir, dll = check_paths(args)
    if not dll:
        return 2
    yaw_path = os.path.join(os.path.dirname(data_dir), YAW_FILE_NAME)
    if not check_game(args):
        return 2
    for var in ("LD_PRELOAD", "MANGOHUD", "MANGOHUD_CONFIG"):
        if os.environ.get(var):
            log("AVISO: %s esta ativo; remova-o ao executar o jogo sob Wine." % var)

    scene_map = discover(data_dir)
    if not scene_map:
        log("ERRO: nenhuma camera de jogo encontrada nas cenas.")
        return 2

    state = load_state()
    current_dll = open(dll, "rb").read()
    backup = state.get("files", {}).get(dll, {}).get("backup",
                                                    dll + BACKUP_SUFFIX)
    if os.path.isfile(backup):
        base_dll = open(backup, "rb").read()
        if sha256(backup) != ORIGINAL_DLL_SHA256:
            log("AVISO: backup do DLL difere do hash original conhecido.")
    else:
        base_dll = current_dll
        if dll_is_patched(base_dll):
            log("ERRO: DLL ja patchado e sem backup; rode restore antes.")
            return 2

    desired = patched_dll_bytes(base_dll, yaw_path)
    log("Camera 1a pessoa (valores fixos):")
    log("  FOV=%.1f near=%.2f far=%.0f Y=%.2f avanco=%.2f pitch=%.1f yaw=%+.1f" %
        (FOV, NEAR, FAR, HEAD_Y, EYE_Z, PITCH_DEG, YAW_DEG))
    log("  DLL: %s" % ("ja patchado" if current_dll == desired
                      else "reconfigurando patch"))
    log("  Cenas: %d" % len(scene_map))

    if args.dry_run:
        log("\n[dry-run] nenhum arquivo foi alterado.")
        return 0

    write_yaw_file(yaw_path, YAW_DEG)
    log("  arquivo do mouse: %s (s,c)" % os.path.basename(yaw_path))

    if current_dll != desired:
        ok, why = verify_integrity(base_dll, desired, yaw_path)
        if not ok:
            log("ERRO: validacao do DLL falhou: %s" % why)
            return 2
        backup_file(dll, state)
        tmp = dll + ".jade-camera-tmp"
        with open(tmp, "wb") as fh:
            fh.write(desired)
        os.replace(tmp, dll)
        log("  DLL patchado (%s)" % sha256(dll))

    UnityPy = _unitypy()
    pitch_q = _pitch_quaternion()
    changed = 0
    for path, pairs in scene_map.items():
        env = UnityPy.load(path)
        assets = env.assets[0]
        touched = False
        for cam_pid, tr_pid in pairs:
            cam = next((o for o in env.objects if o.path_id == cam_pid), None)
            tr = next((o for o in env.objects if o.path_id == tr_pid), None)
            if cam is None or tr is None:
                continue
            raw = bytearray(cam.get_raw_data())
            raw[116:120] = struct.pack("<f", NEAR)
            raw[120:124] = struct.pack("<f", FAR)
            raw[124:128] = struct.pack("<f", FOV)
            raw[128:132] = struct.pack("<i", 0)
            cam.set_raw_data(bytes(raw))

            raw = bytearray(tr.get_raw_data())
            raw[12:28] = pitch_q
            raw[28:40] = struct.pack("<3f", 0.0, HEAD_Y, EYE_Z)
            tr.set_raw_data(bytes(raw))
            touched = True
        if not touched:
            continue
        backup_file(path, state)
        _save_assets(assets, path)
        changed += 1
        log("  %s: %d camera(s)" % (os.path.basename(path), len(pairs)))

    # Overlay externo (se estiver rodando) le este arquivo.
    try:
        with open(os.path.join(os.path.dirname(data_dir), MODE_FILE), "wb") as fh:
            fh.write(b"1")
    except OSError as exc:
        log("  AVISO: nao foi possivel gravar o modo do overlay: %s" % exc)

    save_state(state)
    log("Concluido: %d cena(s) alterada(s)." % changed)
    return 0


def cmd_restore(args):
    data_dir, dll = check_paths(args)
    if not dll:
        return 2
    state = load_state()
    files = list(state.get("files", {}).keys())
    if os.path.isfile(dll) and dll not in files:
        files.append(dll)
    if not check_game(args):
        return 2

    ok_count = fail = 0
    for path in files:
        ok, msg = restore_one(path, state.get("files", {}).get(path, {}),
                              args.dry_run)
        log("  %s: %s" % (os.path.basename(path), msg))
        if ok:
            ok_count += 1
        else:
            fail += 1
    if not args.dry_run:
        state["files"] = {}
        save_state(state)
    log("Restauracao: %d ok, %d falha(s)." % (ok_count, fail))
    if not args.dry_run and os.path.isfile(dll):
        log("DLL apos restauracao: %s" % sha256(dll))
        if sha256(dll) == ORIGINAL_DLL_SHA256:
            log("Hash do DLL confere com o original.")
    return 0 if fail == 0 else 1


def cmd_status(args):
    data_dir, dll = check_paths(args)
    if not dll:
        return 2
    log("Dados: %s" % data_dir)
    log("Jogo/crash handler: %s" % (
        "ABERTO (feche antes de patchar)" if game_running() else "fechado"))
    raw = open(dll, "rb").read()
    log("\nDLL: %s" % os.path.basename(dll))
    log("  sha256: %s" % sha256(dll))
    log("  patch 1a pessoa: %s" % ("SIM" if dll_is_patched(raw) else "NAO"))
    for key, value in preserved_markers(raw).items():
        log("  %s: %s" % (key, "ok" if value else "AUSENTE"))

    UnityPy = _unitypy()
    scene_map = discover(data_dir)
    patched = 0
    for path, pairs in scene_map.items():
        env = UnityPy.load(path)
        for cam_pid, _ in pairs:
            cam = next((o for o in env.objects if o.path_id == cam_pid), None)
            if cam is not None and scene_is_patched(cam.get_raw_data()):
                patched += 1
                break
    log("\nCenas: %d (com camera 1a pessoa: %d)" % (len(scene_map), patched))
    log("Backups .precamera: %d" % sum(
        1 for entry in load_state()["files"].values()
        if os.path.isfile(entry.get("backup", ""))))
    return 0


def build_parser():
    import argparse
    p = argparse.ArgumentParser(
        description="Camera em 1a pessoa fixa - Project Jade v0.48")
    p.add_argument("--data-dir", help="pasta Project Jade MMO_Data")
    sub = p.add_subparsers(dest="command")
    a = sub.add_parser("apply", help="aplica a camera em 1a pessoa")
    a.add_argument("--force-close", action="store_true")
    a.add_argument("--dry-run", action="store_true")
    r = sub.add_parser("restore", help="restaura DLL/cenas dos backups")
    r.add_argument("--force-close", action="store_true")
    r.add_argument("--dry-run", action="store_true")
    sub.add_parser("status", help="mostra o estado atual")
    return p



# ==================== MOUSE LOOK (embutido) ====================
ROOT = os.path.join(os.path.expanduser("~"), ".jade-camera")
PID_FILE = os.path.join(ROOT, "mouse_look.pid")
LOG_FILE = os.path.join(ROOT, "mouse_look.log")
SENSITIVITY = 0.12
BASE_YAW = YAW_DEG
WRITE_INTERVAL = 1.0 / 30.0
XI_RAWMOTION = 17
XI_RAWBUTTONPRESS = 15
XI_RAWBUTTONRELEASE = 16

def _yaw_path():
    env = os.environ.get("JADE_MOUSE_YAW")
    if env:
        return env
    return os.path.join(find_game_dir() or os.path.expanduser("~"), YAW_FILE_NAME)

YAW_PATH = None

def _get_yaw_path():
    global YAW_PATH
    if not YAW_PATH:
        YAW_PATH = _yaw_path()
    return YAW_PATH

def mlog(msg):
    os.makedirs(ROOT, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write("%s\n" % msg)

def mouse_write_yaw(degrees):
    path = _get_yaw_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    half = math.radians(degrees) * 0.5
    data = struct.pack("<2f", math.sin(half), math.cos(half))
    try:
        with open(path, "r+b", buffering=0) as fh:
            fh.seek(0); fh.write(data)
    except OSError:
        with open(path, "wb", buffering=0) as fh:
            fh.write(data)

def mouse_read_yaw():
    try:
        with open(_get_yaw_path(), "rb") as fh:
            data = fh.read(8)
        if len(data) < 8:
            raise ValueError
        s, c = struct.unpack("<2f", data)
        return math.degrees(2.0 * math.atan2(s, c))
    except Exception:
        return BASE_YAW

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
    integral, frac = struct.unpack_from("<iI", data, off)
    return integral + frac / 4294967296.0

def parse_raw(data):
    try:
        _dev, _time, _detail, _src, vlen, _flags, _pad = struct.unpack_from("<HIIHHII", data, 0)
        mask = data[22:22 + vlen * 4]
        start = 22 + vlen * 4
        vals = []
        for byte in mask:
            for bit in range(8):
                if byte & (1 << bit):
                    vals.append(fp3232(data, start))
                    start += 8
        dx = vals[0] if len(vals) > 0 else 0.0
        return dx, 0.0
    except Exception:
        return 0.0, 0.0

def require_middle_button():
    e = os.environ.get("JADE_MOUSE_REQUIRE_MIDDLE", "1").strip().lower()
    return e not in ("0", "false", "no")

def mouse_loop():
    dpy = display.Display()
    dpy.xinput_query_version()
    root = dpy.screen().root
    mask = xinput.RawMotionMask
    for name in ("RawButtonPressMask", "RawButtonReleaseMask"):
        mask |= getattr(xinput, name, 0)
    root.xinput_select_events([(xinput.AllDevices, mask)])
    dpy.sync()
    need_middle = require_middle_button()
    middle_held = False
    yaw = mouse_read_yaw()
    last_write = 0.0
    last_focus_check = 0.0
    focused = False
    mlog("iniciado: sens=%.3f yaw=%.2f middle_hold=%s yaw_path=%s" % (SENSITIVITY, yaw, need_middle, _get_yaw_path()))
    mouse_write_yaw(yaw)
    while True:
        now = time.monotonic()
        if now - last_focus_check >= 0.25:
            new_focused = game_focused(dpy)
            if new_focused != focused:
                mlog("focus=%s" % new_focused)
            focused = new_focused
            last_focus_check = now
            if not focused:
                middle_held = False
        ready, _, _ = select.select([dpy.fileno()], [], [], 0.02)
        if not ready:
            continue
        while dpy.pending_events():
            event = dpy.next_event()
            if getattr(event, "type", 0) != 35:
                continue
            evtype = getattr(event, "evtype", 0)
            if evtype in (XI_RAWBUTTONPRESS, XI_RAWBUTTONRELEASE):
                detail = None
                try:
                    detail = struct.unpack_from("<HIIHHII", event.data, 0)[2]
                except Exception:
                    detail = getattr(event, "detail", None)
                if detail == 2:
                    middle_held = bool(focused) if evtype == XI_RAWBUTTONPRESS else False
                continue
            if not focused or evtype != XI_RAWMOTION:
                continue
            if need_middle and not middle_held:
                continue
            dx, _dy = parse_raw(event.data)
            if not dx:
                continue
            yaw += dx * SENSITIVITY
            if now - last_write >= WRITE_INTERVAL:
                mouse_write_yaw(yaw)
                last_write = now

def _pid():
    try:
        return int(open(PID_FILE, "r", encoding="ascii").read().strip())
    except Exception:
        return 0

def _alive(p):
    if p <= 0: return False
    try:
        os.kill(p, 0); return True
    except Exception:
        return False

def mouse_start():
    os.makedirs(ROOT, exist_ok=True)
    p = _pid()
    if _alive(p):
        log("Mouse look ja em execucao (pid %d)." % p)
        return 0
    # garante yaw file
    yp = _get_yaw_path()
    os.makedirs(os.path.dirname(yp) or ".", exist_ok=True)
    mouse_write_yaw(mouse_read_yaw())
    logf = open(LOG_FILE, "a", encoding="utf-8")
    child = os.fork()
    if child == 0:
        os.setsid()
        os.dup2(logf.fileno(), 1)
        os.dup2(logf.fileno(), 2)
        try:
            mouse_loop()
        except Exception as exc:
            print("ERRO mouse:", exc, flush=True)
        os._exit(1)
    logf.close()
    with open(PID_FILE, "w", encoding="ascii") as fh:
        fh.write("%d\n" % child)
    log("Mouse look iniciado (pid %d)." % child)
    return 0

def mouse_stop():
    p = _pid()
    if not _alive(p):
        log("Mouse look nao estava em execucao.")
    else:
        try:
            os.kill(p, signal.SIGTERM)
            log("Mouse look encerrado (pid %d)." % p)
        except Exception as e:
            log("ERRO ao encerrar: %s" % e)
    try:
        os.unlink(PID_FILE)
    except Exception:
        pass
    return 0

# ==================== RUN / INSTALL ====================

def find_game_exe():
    gd = find_game_dir()
    if not gd:
        return ""
    exe = os.path.join(gd, "Project Jade MMO.exe")
    return exe if os.path.isfile(exe) else ""


def find_bepinex_dir():
    gd = find_game_dir()
    if not gd:
        return ""
    d = os.path.join(gd, "BepInEx")
    return d if os.path.isdir(d) else ""


def install_bepinex_plugin():
    be = find_bepinex_dir()
    if not be:
        log("BepInEx nao encontrado no jogo (instale o BepInEx IL2CPP primeiro). Pulando plugin.")
        return False
    plugin_dir = os.path.join(be, "plugins")
    os.makedirs(plugin_dir, exist_ok=True)
    here = os.path.dirname(os.path.abspath(__file__))
    ok_any = False
    # camera orbit
    local_dll = os.path.join(here, "plugin", "JadeCameraOrbit.dll")
    if os.path.isfile(local_dll):
        shutil.copy2(local_dll, os.path.join(plugin_dir, "JadeCameraOrbit.dll"))
        log("Plugin copiado: %s" % local_dll)
        ok_any = True
    else:
        interop = os.path.join(be, "interop")
        dotnet = shutil.which("dotnet")
        proj = os.path.join(here, "plugin", "JadeCameraOrbit.csproj")
        if dotnet and os.path.isdir(interop) and os.listdir(interop) and os.path.isfile(proj):
            env = os.environ.copy(); env["JADE_GAME_DIR"] = find_game_dir()
            r = subprocess.run([dotnet, "build", "-c", "Release", proj], env=env)
            if r.returncode == 0:
                built = os.path.join(here, "plugin", "bin", "Release", "net6.0", "JadeCameraOrbit.dll")
                if os.path.isfile(built):
                    shutil.copy2(built, os.path.join(plugin_dir, "JadeCameraOrbit.dll"))
                    log("Plugin camera compilado e instalado.")
                    ok_any = True
        else:
            log("Plugin camera nao instalado (sem DLL pronta e sem dotnet/interop).")
    # sky plugin (incluido no projeto)
    sky_local = os.path.join(here, "sky-plugin", "JadeSky.dll")
    if os.path.isfile(sky_local):
        shutil.copy2(sky_local, os.path.join(plugin_dir, "JadeSky.dll"))
        log("Plugin sky copiado: %s" % sky_local)
        ok_any = True
    else:
        interop = os.path.join(be, "interop")
        dotnet = shutil.which("dotnet")
        proj = os.path.join(here, "sky-plugin", "JadeSky.csproj")
        if dotnet and os.path.isdir(interop) and os.listdir(interop) and os.path.isfile(proj):
            env = os.environ.copy(); env["JADE_GAME_DIR"] = find_game_dir()
            r = subprocess.run([dotnet, "build", "-c", "Release", proj, "-o", os.path.join(here, "sky-plugin", "bin")], env=env)
            if r.returncode == 0:
                built = os.path.join(here, "sky-plugin", "bin", "JadeSky.dll")
                if os.path.isfile(built):
                    shutil.copy2(built, os.path.join(plugin_dir, "JadeSky.dll"))
                    log("Plugin sky compilado e instalado.")
                    ok_any = True
    return ok_any


def cmd_run():
    gd = find_game_dir()
    exe = find_game_exe()
    if not gd or not exe:
        log("ERRO: jogo nao encontrado. Defina JADE_DATA_DIR ou instale o Project Jade.")
        return 2
    # (patch de cena legado opcional omitido no modo orbita)
    # plugin (opcional)
    try:
        install_bepinex_plugin()
    except Exception as e:
        log("Aviso: plugin: %s" % e)
    # mouse look
    mouse_start()
    # inicia jogo
    log("Iniciando jogo: %s" % exe)
    if sys.platform == "win32":
        os.startfile(exe)  # type: ignore[attr-defined]
        return 0
    env = os.environ.copy()
    env.setdefault("WINEPREFIX", os.path.expanduser("~/.wine"))
    env["JADE_MOUSE_YAW"] = _get_yaw_path()
    subprocess.Popen(["wine", exe], cwd=gd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log("Jogo iniciado (Wine). Segure o botao do meio do mouse para girar a camera.")
    return 0


def cmd_mouse():
    sub = sys.argv[2] if len(sys.argv) > 2 else "start"
    if sub == "start": return mouse_start()
    if sub == "stop": return mouse_stop()
    if sub == "status":
        p=_pid(); log("Mouse look: %s (yaw=%.2f)" % ("ativo pid %d"%p if _alive(p) else "parado", mouse_read_yaw())); return 0
    if sub == "run":
        mouse_loop(); return 0
    log("Uso: jade_camera.py mouse [start|stop|status]"); return 2


def cmd_status():
    gd = find_game_dir()
    exe = find_game_exe()
    be = find_bepinex_dir()
    p=_pid()
    log("Jogo: %s" % (exe or "(nao encontrado)"))
    log("Data: %s" % (find_data_dir() or "(nao encontrado)"))
    log("BepInEx: %s" % (be or "(nao instalado)"))
    plugin = os.path.join(be, "plugins", "JadeCameraOrbit.dll") if be else ""
    log("Plugin orbit: %s" % ("SIM" if plugin and os.path.isfile(plugin) else "NAO"))
    log("Mouse look: %s" % ("ativo pid %d"%p if _alive(p) else "parado"))
    log("Yaw file: %s" % _get_yaw_path())
    return 0

# patch command uses original logic by reusing functions already in this file
# (find_data_dir, etc). We keep original patch implementation below by calling into it.

def cmd_patch():
    # Patch de cena (legado/1a pessoa) - use a versão completa do repo se precisar.
    log("Patch de cena: use o BepInEx + 'run' para modo orbita (recomendado).")
    log("Para patch de cena legado, use o script original do projeto.")
    return 0


def cmd_restore():
    log("Restore legado: use o script original do projeto.")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = (argv[0].lower() if argv else "run")
    if cmd in ("run", "start"): return cmd_run()
    if cmd == "mouse": return cmd_mouse()
    if cmd == "status": return cmd_status()
    if cmd == "patch": return cmd_patch()
    if cmd == "restore": return cmd_restore()
    if cmd == "stop": return mouse_stop()
    if cmd == "install-plugin": return 0 if install_bepinex_plugin() else 1
    log(__doc__)
    return 2
