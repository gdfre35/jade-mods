#!/usr/bin/env python3
"""Ferramenta v2 para trocar modelos 3D de player e mobs do Project Jade.

Reescrita completa da interface e do fluxo de aplicacao. O motor de edicao dos
assets continua em ``model_patcher`` (UnityPy), mas nenhuma acao da interface e
silenciosa: preparar, aplicar, verificar e restaurar sao sempre registrados.

Nao depende do bot nem do mod de som. Nada e enviado a servidores externos.
"""

import argparse
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

IS_WIN = sys.platform == "win32"
BASE = os.path.dirname(os.path.abspath(__file__))
USERDIR = os.environ.get("JADE_MODEL_USERDIR") or os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    if IS_WIN else os.path.expanduser("~"),
    ".jade-model")
CONFIG_PATH = os.environ.get("JADE_MODEL_CONFIG") or os.path.join(USERDIR, "model-settings-v2.txt")
STATE_PATH = os.environ.get("JADE_MODEL_STATE") or os.path.join(USERDIR, "model_state_v2.txt")
LOG_PATH = os.environ.get("JADE_MODEL_LOG") or os.path.join(USERDIR, "model-tool-v2.log")
GAME_EXE_NAME = "Project Jade MMO.exe"
VERSION = "v2"

try:
    import model_patcher as model_patch
except Exception as exc:  # pragma: no cover - apenas para build quebrado
    model_patch = None
    IMPORT_ERROR = str(exc)
else:
    IMPORT_ERROR = ""


# ---------------------------------------------------------------------------
# infraestrutura
# ---------------------------------------------------------------------------

def ensure_dirs():
    os.makedirs(USERDIR, exist_ok=True)
    for path in (LOG_PATH, CONFIG_PATH, STATE_PATH):
        if not os.path.isfile(path):
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    if path == CONFIG_PATH:
                        json.dump({"body_color": -1, "cape_style": -1, "enabled": False}, fh)
                    elif path == STATE_PATH:
                        json.dump({"ok": "0"}, fh)
                    else:
                        fh.write("")
            except OSError:
                pass


def log(msg):
    texto = str(msg)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), texto))
    except OSError:
        pass
    try:
        print("[jade-model %s] %s" % (VERSION, texto), flush=True)
    except OSError:
        pass


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {"body_color": -1, "cape_style": -1, "enabled": False}


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)


def game_processes():
    """Devolve [(pid, nome)] do jogo e do crash handler."""
    found = []
    if IS_WIN:
        try:
            out = subprocess.check_output(
                ["tasklist", "/FO", "CSV", "/NH"], text=True,
                stderr=subprocess.DEVNULL)
            for line in out.splitlines():
                if "Project Jade MMO.exe" in line or "UnityCrashHandler64.exe" in line:
                    parts = [p.strip('"') for p in line.split('","')]
                    if len(parts) >= 2 and parts[1].isdigit():
                        found.append((int(parts[1]), parts[0]))
        except Exception:
            pass
    else:
        try:
            out = subprocess.check_output(["ps", "-eo", "pid=,comm="], text=True,
                                          stderr=subprocess.DEVNULL)
            for line in out.splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) != 2:
                    continue
                name = parts[1]
                if name.startswith("Project Jade MM") or name.startswith("UnityCrashHandl"):
                    found.append((int(parts[0]), name))
        except Exception:
            pass
    return found


def game_running():
    return bool(game_processes())


def close_games(progress=None):
    """Fecha jogo e crash handler antes de editar assets. Nao pergunta."""
    found = game_processes()
    if not found:
        if progress:
            progress("jogo ja estava fechado")
        return 0
    if progress:
        progress("fechando %d processo(s) do jogo..." % len(found))
    for pid, name in found:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.time() + 6
    while time.time() < deadline and game_running():
        time.sleep(0.2)
    if game_running():
        for pid, _ in game_processes():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        deadline = time.time() + 5
        while time.time() < deadline and game_running():
            time.sleep(0.2)
    left = game_processes()
    if left:
        raise RuntimeError("nao foi possivel fechar: %s" % ", ".join(n for _, n in left))
    if progress:
        progress("jogo e crash handler fechados")
    return len(found)


def find_game_exe():
    env = os.environ.get("JADE_GAME_EXE")
    if env and os.path.isfile(env):
        return env
    if IS_WIN:
        return None
    base = os.path.expanduser("~/.wine/drive_c/Project Jade/Game")
    if not os.path.isdir(base):
        return None
    found = []
    for cur, dirs, files in os.walk(base):
        if GAME_EXE_NAME in files:
            found.append(os.path.join(cur, GAME_EXE_NAME))
    if not found:
        return None

    def version_key(path):
        m = re.search(r"v(\d+)\.(\d+)", path)
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)

    # Prefere a versao mais recente (ex.: v0.48, a mesma dos assets editados).
    return sorted(found, key=version_key)[-1]


def launch_game(progress=None):
    exe = find_game_exe()
    if not exe:
        raise RuntimeError("nao achei '%s'. Defina JADE_GAME_EXE." % GAME_EXE_NAME)
    env = os.environ.copy()
    # MangoHud e LD_PRELOAD do detector derrubam Direct3D sob Wine (tela cinza).
    for key in ("MANGOHUD", "MANGOHUD_CONFIG", "MANGOHUD_CONFIGFILE", "LD_PRELOAD"):
        env.pop(key, None)
    game_log = os.path.join(USERDIR, "game-v2.log")
    logf = open(game_log, "ab")
    if IS_WIN:
        subprocess.Popen([exe], cwd=os.path.dirname(exe), env=env,
                         stdout=logf, stderr=logf)
    else:
        subprocess.Popen(["wine", exe], cwd=os.path.dirname(exe), env=env,
                         stdout=logf, stderr=logf, start_new_session=True)
    logf.close()
    msg = "jogo iniciado sem injecao: %s" % exe
    if progress:
        progress(msg)
    log(msg)
    return exe


def normalize_model_folder(folder):
    """Se o usuario escolheu a pasta do bundle, usa a pasta raiz do modelo."""
    folder = os.path.abspath(os.path.expanduser((folder or "").strip()))
    if not os.path.isdir(folder):
        return folder
    if os.path.basename(folder).lower() == "jade-model-bundle":
        parent = os.path.dirname(folder)
        if os.path.isdir(parent):
            return parent
    return folder


# ---------------------------------------------------------------------------
# verificacao do resultado
# ---------------------------------------------------------------------------

def _mesh_counts(mesh):
    verts = int(getattr(mesh.m_VertexData, "m_VertexCount", 0) or 0)
    tris = sum(int(s.indexCount) for s in (getattr(mesh, "m_SubMeshes", []) or [])) // 3
    bones = len(getattr(mesh, "m_BindPose", []) or [])
    return verts, tris, bones


def verify_apply(target, info=None, progress=None):
    """Rele os assets e confirma o que foi gravado."""
    if model_patch is None:
        raise RuntimeError("model_patcher indisponivel: %s" % IMPORT_ERROR)
    UnityPy = model_patch._unitypy()
    info = info or model_patch.target_info(target)
    data_dir = model_patch._game_data_dir()
    path = os.path.join(data_dir, info["file"])
    env = UnityPy.load(path)
    try:
        objs = {o.path_id: o for o in env.objects}

        if info.get("mode") == "inplace":
            mesh_id = int(info.get("mesh_id", 0))
            material_ids = list(info.get("material_ids") or [])
        else:
            holder = next((int(x) for x in info.get("mesh_filters", ()) if int(x) in objs), 0)
            mesh_id = int(objs[holder].read().m_Mesh.m_PathID) if holder else 0
            renderer = next((int(x) for x in info.get("renderers", ()) if int(x) in objs), 0)
            material_ids = []
            if renderer:
                material_ids = [int(getattr(m, "m_PathID", 0))
                                for m in objs[renderer].read().m_Materials]

        if mesh_id not in objs or objs[mesh_id].type.name != "Mesh":
            raise RuntimeError("verificacao falhou: mesh %d ausente" % mesh_id)
        mesh = objs[mesh_id].read()
        verts, tris, bones = _mesh_counts(mesh)

        tex_id = 0
        mat_id = material_ids[0] if material_ids else 0
        if mat_id in objs and objs[mat_id].type.name == "Material":
            mat = objs[mat_id].read()
            for key, prop in mat.m_SavedProperties.m_TexEnvs:
                if key in ("_MainTex", "_BaseMap"):
                    tex_id = int(getattr(prop.m_Texture, "m_PathID", 0) or 0)
                    if tex_id:
                        break

        media = ""
        if tex_id in objs and objs[tex_id].type.name == "Texture2D":
            try:
                from PIL import ImageStat
                img = model_patch._decode_texture(objs[tex_id].read()).convert("RGB")
                rgb = [round(x, 1) for x in ImageStat.Stat(img).mean]
                media = " media=%s" % rgb
            except Exception:
                pass

        msg = ("verificado: alvo=%s mesh=%d vertices=%d triangulos=%d bones=%d "
               "material=%d textura=%d%s" %
               (target, mesh_id, verts, tris, bones, mat_id, tex_id, media))
        if progress:
            progress(msg)
        else:
            log(msg)
        return {"mesh": mesh_id, "vertices": verts, "triangles": tris,
                "bones": bones, "material": mat_id, "texture": tex_id}
    finally:
        model_patch._close_env_streams(env)


# ---------------------------------------------------------------------------
# operacoes
# ---------------------------------------------------------------------------

def do_apply(folder, target, fit=True, progress=None, texture_path=None,
             target_triangles=0):
    """Prepara, aplica e verifica. Chamado pelo GUI e pela linha de comando."""
    if model_patch is None:
        raise RuntimeError("model_patcher indisponivel: %s" % IMPORT_ERROR)
    folder = normalize_model_folder(folder)
    if not os.path.isdir(folder):
        raise RuntimeError("pasta de modelo nao encontrada: %s" % folder)

    info = model_patch.target_info(target)
    if progress:
        progress("alvo: %s (%s)" % (target, info["label"]))

    close_games(progress)

    cfg = load_config()
    cfg["last_model_folder"] = folder
    save_config(cfg)

    if progress:
        progress("preparando modelo: %s" % folder)
    bundle = model_patch.prepare_model_folder(folder, progress, target_triangles)
    if progress:
        progress("AssetBundle: %s" % bundle)

    result = model_patch.apply_model(folder, target, progress, fit=fit,
                                     texture_path=texture_path,
                                     target_triangles=target_triangles)
    check = verify_apply(target, info, progress)
    # verify_apply traz contagens/material; inspect_model traz limites reais,
    # pesos de osso, assinatura da textura e os avisos consistentes do botao
    # "Verificar". Usar os dois evita o antico "Nenhum problema detectado"
    # baseado apenas em contagens.
    check.update(model_patch.inspect_model(target, progress) or {})
    return {"result": result, "check": check, "files": result.get("files", []),
            "bundle": bundle}


def do_restore(target, progress=None):
    if model_patch is None:
        raise RuntimeError("model_patcher indisponivel: %s" % IMPORT_ERROR)
    close_games(progress)
    files = model_patch.restore_model(target, progress)
    if progress:
        progress("restaurado: %s" % target)
    log("restaurado %s" % target)
    return {"files": files}


def do_check(target, progress=None):
    return model_patch.inspect_model(target, progress)


def do_fix_size(target, progress=None):
    close_games(progress)
    return model_patch.fix_size(target, progress)


def do_fix_bones(target, progress=None):
    close_games(progress)
    return model_patch.fix_bones(target, progress)


def do_fix_texture(target, folder=None, texture_path=None, progress=None):
    close_games(progress)
    if not folder and not texture_path:
        folder = load_config().get("last_model_folder") or ""
    return model_patch.fix_texture(target, folder=folder,
                                   texture_path=texture_path, progress=progress)


# ---------------------------------------------------------------------------
# interface grafica
# ---------------------------------------------------------------------------

class App:
    def __init__(self, root):
        self.root = root
        self.root.title("Project Jade - Troca de modelos %s" % VERSION)
        self.root.geometry("940x720")
        self.root.minsize(880, 650)

        self.q = queue.Queue()
        self.busy = False
        self.targets = model_patch.list_targets() if model_patch else []
        self.by_id = {t["id"]: t for t in self.targets}
        self.filtered = list(self.targets)

        main = ttk.Frame(root, padding=12)
        main.pack(fill="both", expand=True)

        top = ttk.Frame(main)
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="Troca de modelo 3D - %s" % VERSION,
                  font=("TkDefaultFont", 13, "bold")).pack(side="left")
        self.status = tk.StringVar(value="Pronto")
        ttk.Label(top, textvariable=self.status, foreground="#075",
                  font=("TkDefaultFont", 10, "bold")).pack(side="right")

        ttk.Label(main, text="1. Escolha o alvo (player ou mob):").pack(anchor="w")
        search_row = ttk.Frame(main)
        search_row.pack(fill="x", pady=(2, 4))
        self.search = tk.StringVar()
        entry_search = ttk.Entry(search_row, textvariable=self.search, width=48)
        entry_search.pack(side="left")
        entry_search.bind("<KeyRelease>", self.on_search)
        ttk.Button(search_row, text="Limpar filtro",
                   command=lambda: (self.search.set(""), self.on_search())).pack(side="left", padx=(6, 0))

        list_frame = ttk.Frame(main)
        list_frame.pack(fill="both", expand=True, pady=(0, 8))
        self.tree = ttk.Treeview(list_frame, columns=("id", "tipo", "detalhe"),
                                 show="headings", height=9)
        self.tree.heading("id", text="ID do alvo")
        self.tree.heading("tipo", text="Tipo")
        self.tree.heading("detalhe", text="Detalhe")
        self.tree.column("id", width=230, anchor="w")
        self.tree.column("tipo", width=80, anchor="w")
        self.tree.column("detalhe", width=560, anchor="w")
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.refresh_targets()

        ttk.Label(main, text="2. Escolha a pasta do modelo (GLB/FBX/OBJ/DAE + textura, ou AssetBundle):").pack(anchor="w")
        folder_row = ttk.Frame(main)
        folder_row.pack(fill="x", pady=(3, 4))
        self.folder = tk.StringVar(value=(load_config().get("last_model_folder") or ""))
        self.folder_entry = ttk.Entry(folder_row, textvariable=self.folder, width=88)
        self.folder_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(folder_row, text="Procurar...", command=self.choose_folder).pack(side="right", padx=(6, 0))

        ttk.Label(main, text="3. Textura (opcional): deixe vazio para escolher automaticamente; "
                  "use se a textura vier errada.").pack(anchor="w")
        tex_row = ttk.Frame(main)
        tex_row.pack(fill="x", pady=(3, 4))
        self.texture_file = tk.StringVar()
        ttk.Entry(tex_row, textvariable=self.texture_file, width=88).pack(
            side="left", fill="x", expand=True)
        ttk.Button(tex_row, text="Procurar...", command=self.choose_texture).pack(
            side="right", padx=(6, 0))
        ttk.Button(tex_row, text="Limpar", command=self.clear_texture).pack(
            side="right")
        # Textura manual e por modelo: se o usuario trocar a pasta, a selecao
        # anterior nao pode continuar sobrescrevendo a textura do novo bundle.
        self.folder.trace_add("write", self._folder_changed)

        opts = ttk.Frame(main)
        opts.pack(fill="x", pady=(0, 6))
        self.fit = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Ajustar escala/posicao pelo AABB original",
                        variable=self.fit).pack(side="left")
        ttk.Label(opts, text="  Triangulos alvo (0 = padrao):").pack(side="left", padx=(10, 2))
        self.triangles = tk.StringVar(value="0")
        ttk.Entry(opts, textvariable=self.triangles, width=9).pack(side="left")

        self.buttons = []
        btn_row = ttk.Frame(main)
        btn_row.pack(fill="x", pady=(0, 4))

        def add_button(parent, text, command, side="left", padx=0):
            button = ttk.Button(parent, text=text, command=command)
            button.pack(side=side, padx=padx)
            self.buttons.append(button)
            return button

        self.btn_apply = add_button(btn_row, "Aplicar modelo", self.on_apply)
        self.btn_restore = add_button(btn_row, "Restaurar original", self.on_restore, padx=6)
        add_button(btn_row, "Abrir jogo", self.on_launch, padx=6)
        add_button(btn_row, "Fechar", root.destroy, side="right")

        diag = ttk.Frame(main)
        diag.pack(fill="x", pady=(0, 8))
        add_button(diag, "Verificar tamanho/poligonos/ossos/textura", self.on_check)
        add_button(diag, "Corrigir tamanho", self.on_fix_size, padx=6)
        add_button(diag, "Corrigir textura", self.on_fix_texture, padx=6)
        add_button(diag, "Corrigir ossos/animacao", self.on_fix_bones, padx=6)

        ttk.Label(main, text="Log (tambem salvo em %s):" % LOG_PATH,
                  foreground="#444").pack(anchor="w")
        self.log_box = tk.Text(main, height=14, state="disabled", wrap="word")
        self.log_box.pack(fill="both", expand=True)
        self.log_box.configure(font="TkFixedFont")

        self.append_log("Ferramenta %s pronta. Selecione o alvo e a pasta do modelo." % VERSION)
        self.append_log("Ao aplicar/restaurar, jogo e UnityCrashHandler64.exe sao fechados automaticamente.")
        self.poll()

    # -- UI helpers --------------------------------------------------------

    def refresh_targets(self):
        term = self.search.get().strip().lower()
        self.filtered = [t for t in self.targets
                         if not term or term in (t["id"] + " " + t["label"] + " " + t["detail"]).lower()]
        for item in self.tree.get_children():
            self.tree.delete(item)
        for t in self.filtered:
            self.tree.insert("", "end", values=(t["id"], t["kind"], t["detail"]))
        if self.filtered:
            self.tree.selection_set(self.tree.get_children()[0])

    def on_search(self, _event=None):
        self.refresh_targets()

    def selected_target(self):
        sel = self.tree.selection()
        if not sel:
            return None
        try:
            idx = self.tree.index(sel[0])
            return self.filtered[idx]["id"]
        except Exception:
            return None

    def append_log(self, msg):
        texto = str(msg)
        self.log_box.configure(state="normal")
        self.log_box.insert("end", texto + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")
        log(texto)

    def set_busy(self, value, status=None):
        self.busy = value
        state = "disabled" if value else "normal"
        for button in getattr(self, "buttons", []):
            if button.winfo_exists():
                button.configure(state=state)
        self.status.set(status or ("Trabalhando..." if value else "Pronto"))
        self.root.update_idletasks()

    def progress(self, msg):
        self.q.put(("log", msg))

    def poll(self):
        while True:
            try:
                item = self.q.get_nowait()
            except queue.Empty:
                break
            kind = item[0]
            if kind == "log":
                self.append_log(item[1])
            elif kind == "status":
                self.status.set(item[1])
            elif kind == "done":
                ok, texto = item[1], item[2]
                self.append_log(texto)
                self.set_busy(False)
                if ok:
                    messagebox.showinfo("Modelo 3D", texto)
                else:
                    messagebox.showerror("Modelo 3D", texto)
        self.root.after(120, self.poll)

    def start_worker(self, operation, label, func):
        if self.busy:
            texto = "Ja ha uma operacao em andamento. Aguarde o termino."
            self.append_log("AVISO: " + texto)
            messagebox.showinfo("Modelo 3D", texto)
            return
        folder = self.folder.get().strip()
        target = self.selected_target()
        if operation != "launch" and not target:
            self.append_log("ERRO: selecione um alvo na lista.")
            messagebox.showerror("Modelo 3D", "Selecione um alvo na lista.")
            return
        if operation == "apply" and (not folder or not os.path.isdir(os.path.expanduser(folder))):
            self.append_log("ERRO: pasta de modelo invalida: %s" % (folder or "(vazia)"))
            messagebox.showerror("Modelo 3D", "Escolha uma pasta de modelo valida.")
            return
        self.set_busy(True, label)
        self.append_log("== %s: alvo=%s%s" %
                        (label, target, (" pasta=%s" % folder) if operation == "apply" else ""))

        def runner():
            try:
                result = func()
                msg = self.format_success(operation, target, result)
                self.q.put(("done", True, msg))
            except Exception as exc:
                msg = "ERRO: %s\n\nVeja o log: %s" % (exc, LOG_PATH)
                log(msg)
                self.q.put(("done", False, msg))

        threading.Thread(target=runner, daemon=True).start()

    def format_success(self, operation, target, result):
        if operation == "launch":
            return "Jogo iniciado. Verifique visualmente o modelo no jogo."
        if operation in ("check", "fix_size", "fix_texture", "fix_bones"):
            data = result or {}
            cur = data.get("current", {})
            orig = data.get("original", {})
            titulo = {"check": "Verificacao", "fix_size": "Tamanho corrigido",
                      "fix_texture": "Textura corrigida",
                      "fix_bones": "Ossos/animacao corrigidos"}[operation]
            real = cur.get("real_extent") or cur.get("extent") or [0, 0, 0]
            ref = orig.get("real_extent") or orig.get("extent") or [0, 0, 0]
            ratios = data.get("size_ratios") or []
            ratio_txt = "/".join("%.2fx" % x for x in ratios) or "-"
            sig = cur.get("texture_signature_ok")
            sig_txt = {True: "confere", False: "DIVERGE", None: "sem referencia"}.get(sig)
            lines = [
                "%s: %s" % (titulo, target),
                "mesh=%s | vertices=%s | triangulos=%s" %
                (cur.get("mesh"), cur.get("vertices"), cur.get("triangles")),
                "limites reais=%s | original=%s | razoes X/Y/Z=%s" %
                (real, ref, ratio_txt),
                "textura=%s media=%s (%s)" %
                (cur.get("texture"), cur.get("texture_mean"), sig_txt),
                "ossos=%s (original %s) | bindposes=%s (original %s)" %
                (cur.get("bones"), orig.get("bones"), cur.get("bindposes"),
                 orig.get("bindposes")),
                "vertices com peso de osso=%s (original %s) | erro max. soma=%s" %
                (cur.get("skin_vertices"), orig.get("skin_vertices"),
                 cur.get("skin_weight_sum_error")),
                "hashes de ossos=%s (original %s)" %
                (cur.get("bone_hashes"), orig.get("bone_hashes")),
            ]
            warnings = data.get("warnings") or []
            if warnings:
                lines.append("")
                lines.append("Avisos:")
                lines.extend("- " + w for w in warnings)
            else:
                lines.append("")
                lines.append("Sem avisos automaticos. Confirme visualmente no jogo.")
            return "\n".join(lines)
        if operation == "apply":
            check = result.get("check", {})
            cur = check.get("current", check)
            tex_info = (result.get("result") or {}).get("texture_info") or {}
            sig = cur.get("texture_signature_ok")
            sig_txt = {True: "confere", False: "DIVERGE", None: "-"}.get(sig)
            real = cur.get("real_extent") or cur.get("extent")
            lines = [
                "Modelo aplicado em '%s'." % target,
                "",
                "mesh=%s | vertices=%s | triangulos=%s | bones=%s" %
                (check.get("mesh"), check.get("vertices"),
                 check.get("triangles"), check.get("bones")),
                "material=%s | textura=%s (%s)" %
                (check.get("material"), check.get("texture"),
                 tex_info.get("name", "?")),
                "limites reais=%s | razoes=%s | vertices com peso=%s | textura=%s" %
                (real,
                 "/".join("%.2fx" % x for x in (check.get("size_ratios") or [])),
                 cur.get("skin_vertices"), sig_txt),
            ]
            warnings = check.get("warnings") or []
            if warnings:
                lines.append("Avisos:")
                lines.extend("- " + w for w in warnings)
            lines.extend(["", "Arquivos: %s" %
                          ", ".join(os.path.basename(p)
                                    for p in result.get("files", [])),
                          "Clique em 'Verificar...' ou 'Abrir jogo' para conferir."])
            return "\n".join(lines)
        return ("Original de '%s' restaurado.\nArquivos: %s" %
                (target, ", ".join(os.path.basename(p) for p in result.get("files", []))))

    # -- acoes -------------------------------------------------------------

    def _folder_changed(self, *_args):
        if self.texture_file.get().strip():
            self.texture_file.set("")
            self.append_log("pasta alterada: textura manual limpa (uso automatico)")

    def choose_folder(self):
        folder = filedialog.askdirectory(title="Pasta do modelo 3D")
        if folder:
            self.folder.set(folder)
            self.append_log("pasta escolhida: %s" % folder)
            self.append_log("A preparacao/conversao acontece ao clicar em 'Aplicar modelo'.")

    def choose_texture(self):
        path = filedialog.askopenfilename(
            title="Textura de cor (albedo)",
            filetypes=[("Imagens", "*.png *.jpg *.jpeg *.tga *.psd *.bmp"),
                       ("Todos", "*.*")])
        if path:
            self.texture_file.set(path)
            self.append_log("textura escolhida: %s" % path)

    def clear_texture(self):
        if self.texture_file.get().strip():
            self.texture_file.set("")
            self.append_log("textura manual limpa (uso automatico)")

    def _triangles_value(self):
        try:
            return max(0, int(self.triangles.get().strip() or 0))
        except ValueError:
            raise RuntimeError("Numero de triangulos invalido: %s" % self.triangles.get())

    def on_apply(self):
        target = self.selected_target()
        folder = self.folder.get().strip()
        fit = self.fit.get()
        texture = self.texture_file.get().strip()
        triangles = self._triangles_value()
        if texture and not os.path.isfile(os.path.expanduser(texture)):
            self.append_log("ERRO: textura nao encontrada: %s" % texture)
            messagebox.showerror("Modelo 3D", "Textura nao encontrada.")
            return

        def work():
            return do_apply(folder, target, fit=fit, progress=self.progress,
                            texture_path=texture or None,
                            target_triangles=triangles)

        self.start_worker("apply", "Aplicando modelo...", work)

    def on_check(self):
        target = self.selected_target()
        self.start_worker("check", "Verificando...",
                          lambda: do_check(target, self.progress))

    def on_fix_size(self):
        target = self.selected_target()
        self.start_worker("fix_size", "Corrigindo tamanho...",
                          lambda: do_fix_size(target, self.progress))

    def on_fix_texture(self):
        target = self.selected_target()
        texture = self.texture_file.get().strip()
        folder = self.folder.get().strip()
        if texture and not os.path.isfile(os.path.expanduser(texture)):
            messagebox.showerror("Modelo 3D", "Textura nao encontrada.")
            return
        self.start_worker("fix_texture", "Corrigindo textura...",
                          lambda: do_fix_texture(target, folder, texture or None,
                                                 self.progress))

    def on_fix_bones(self):
        target = self.selected_target()
        self.start_worker("fix_bones", "Corrigindo ossos/animacao...",
                          lambda: do_fix_bones(target, self.progress))

    def on_restore(self):
        target = self.selected_target()
        if not target:
            self.append_log("ERRO: selecione um alvo na lista.")
            messagebox.showerror("Modelo 3D", "Selecione um alvo na lista.")
            return
        if not messagebox.askyesno("Modelo 3D", "Restaurar o original de '%s'?" % target):
            return

        def work():
            return do_restore(target, self.progress)

        self.start_worker("restore", "Restaurando original...", work)

    def on_launch(self):
        def work():
            launch_game(self.progress)
            return {}
        self.start_worker("launch", "Abrindo jogo...", work)


def run_gui():
    if model_patch is None:
        root = tk.Tk()
        root.title("Modelo 3D - erro")
        messagebox.showerror("Modelo 3D", "Falha ao carregar model_patcher: %s" % IMPORT_ERROR)
        return
    root = tk.Tk()
    App(root)
    root.mainloop()


# ---------------------------------------------------------------------------
# linha de comando
# ---------------------------------------------------------------------------

def print_targets():
    if model_patch is None:
        raise RuntimeError("model_patcher indisponivel: %s" % IMPORT_ERROR)
    for t in model_patch.list_targets():
        print("%-24s %-10s %s" % (t["id"], t["kind"], t["detail"]))


def main():
    parser = argparse.ArgumentParser(
        description="Troca de modelos 3D do player e mobs (Project Jade) - %s" % VERSION)
    parser.add_argument("--gui", action="store_true", help="abre a interface grafica")
    parser.add_argument("--list-models", action="store_true", help="lista os alvos disponiveis")
    parser.add_argument("--model-folder", metavar="PASTA", help="pasta do modelo 3D")
    parser.add_argument("--model-target", metavar="ALVO", help="alvo (use --list-models)")
    parser.add_argument("--restore-model", metavar="ALVO", help="restaura o original do alvo")
    parser.add_argument("--texture-file", metavar="IMAGEM", help="textura de cor forcada")
    parser.add_argument("--triangles", type=int, default=0,
                        help="alvo de triangulos na conversao (0 = padrao)")
    parser.add_argument("--inspect", metavar="ALVO", help="verifica tamanho/poligonos/ossos/textura")
    parser.add_argument("--fix-size", metavar="ALVO", help="reajusta o tamanho ao original")
    parser.add_argument("--fix-texture", metavar="ALVO", help="tenta corrigir a textura")
    parser.add_argument("--fix-bones", metavar="ALVO", help="restaura bindposes/ossos/hashes")
    parser.add_argument("--no-fit", action="store_true", help="nao ajusta escala/posicao pelo AABB")
    parser.add_argument("--start-game", action="store_true", help="abre o jogo sem injecao")
    parser.add_argument("--no-game", action="store_true", help="nao abre o jogo")
    parser.add_argument("--status", action="store_true", help="mostra o estado/config")
    parser.add_argument("--body-color", type=int, help="cor do corpo (-1 = nao alterar)")
    parser.add_argument("--cape-style", type=int, help="estilo da capa (-1 = nao alterar)")
    parser.add_argument("--enable", dest="enable", action="store_true")
    parser.add_argument("--disable", dest="enable", action="store_false")
    parser.set_defaults(enable=None)
    args = parser.parse_args()

    ensure_dirs()

    if args.list_models:
        print_targets()
        return

    if args.status:
        print("config:", json.dumps(load_config(), ensure_ascii=False))
        print("estado:", open(STATE_PATH, encoding="utf-8").read().strip())
        print("log:", LOG_PATH)
        return

    if args.body_color is not None or args.cape_style is not None or args.enable is not None:
        cfg = load_config()
        if args.body_color is not None:
            cfg["body_color"] = args.body_color
        if args.cape_style is not None:
            cfg["cape_style"] = args.cape_style
        if args.enable is not None:
            cfg["enabled"] = bool(args.enable)
        save_config(cfg)
        with open(STATE_PATH, "w", encoding="utf-8") as fh:
            json.dump({"ok": "1" if cfg.get("enabled") else "0"}, fh)
        print("config atualizada:", json.dumps(cfg, ensure_ascii=False))
        return

    if args.restore_model:
        do_restore(args.restore_model, log)
        return

    if args.inspect:
        info = do_check(args.inspect, log)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return

    if args.fix_size:
        info = do_fix_size(args.fix_size, log)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return

    if args.fix_texture:
        info = do_fix_texture(args.fix_texture,
                              os.environ.get("JADE_MODEL_FOLDER"),
                              args.texture_file, log)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return

    if args.fix_bones:
        info = do_fix_bones(args.fix_bones, log)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return

    if args.model_folder or args.model_target:
        if not args.model_folder or not args.model_target:
            raise RuntimeError("use --model-folder PASTA --model-target ALVO")
        result = do_apply(args.model_folder, args.model_target,
                          fit=not args.no_fit, progress=log,
                          texture_path=args.texture_file,
                          target_triangles=args.triangles)
        check = result["check"]
        print("OK: modelo aplicado e verificado.")
        print("mesh=%(mesh)s vertices=%(vertices)s triangulos=%(triangles)s "
              "bones=%(bones)s material=%(material)s textura=%(texture)s" % check)
        return

    if args.gui:
        run_gui()
        return

    if args.start_game or (not args.no_game and not game_running()):
        launch_game(log)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log("ERRO fatal: %s" % exc)
        print("ERRO: %s" % exc, file=sys.stderr)
        if "--gui" in sys.argv:
            try:
                root = tk.Tk()
                root.withdraw()
                messagebox.showerror("Modelo 3D", "ERRO: %s\n\nLog: %s" % (exc, LOG_PATH))
            except Exception:
                pass
        sys.exit(1)
