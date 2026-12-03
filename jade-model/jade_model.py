#!/usr/bin/env python3
"""Ferramenta separada para alterar a aparencia local do player do Project Jade.

Nao depende do mod de som nem do bot. O detector/probe injetado apenas escreve
campos visuais no processo do jogo; nada e enviado a servidores externos.
"""

import argparse
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

IS_WIN = sys.platform == "win32"
MEIPASS = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.dirname(os.path.abspath(__file__))
USERDIR = os.environ.get("JADE_MODEL_USERDIR") or os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    if IS_WIN else os.path.expanduser("~"),
    ".jade-model",
)
CONFIG_PATH = os.environ.get("JADE_MODEL_CONFIG") or os.path.join(USERDIR, "model-settings.txt")
STATE_PATH = os.environ.get("JADE_MODEL_STATE") or os.path.join(USERDIR, "model_state.txt")
LOG_PATH = os.environ.get("JADE_MODEL_LOG") or os.path.join(USERDIR, "model.log")
GUI_MODEL_LOG_PATH = os.environ.get("JADE_MODEL_GUI_LOG") or os.path.join(
    USERDIR, "model-tool.log")
LIBNAME = "jade_model_probe.dll" if IS_WIN else "jade_model_probe.so"
GAME_EXE_NAME = "Project Jade MMO.exe"

if IS_WIN:
    try:
        import injetar_model
    except Exception:
        injetar_model = None
else:
    injetar_model = None

try:
    import model_patcher as model_patch
except Exception:
    model_patch = None


def log(msg):
    print("[jade-model] %s" % msg, flush=True)


def ensure_dirs():
    os.makedirs(USERDIR, exist_ok=True)
    for p in (CONFIG_PATH, STATE_PATH, LOG_PATH, GUI_MODEL_LOG_PATH):
        parent = os.path.dirname(os.path.abspath(p))
        if parent:
            os.makedirs(parent, exist_ok=True)


def load_config():
    cfg = {"enabled": 1, "body_color_id": 0, "cape_style": 0, "apply_ms": 250}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith(("#", ";")) or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key in cfg:
                    try:
                        cfg[key] = int(val.strip())
                    except ValueError:
                        pass
    except OSError:
        pass
    return cfg


def save_config(cfg):
    ensure_dirs()
    lines = [
        "# aparencia local do player (Project Jade)",
        "enabled=%d" % int(bool(cfg.get("enabled", 1))),
        "body_color_id=%d" % int(cfg.get("body_color_id", 0)),
        "cape_style=%d" % int(cfg.get("cape_style", 0)),
        "apply_ms=%d" % int(cfg.get("apply_ms", 250)),
        "",
    ]
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def read_state():
    out = {}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as fh:
            for line in fh:
                for part in line.strip().split():
                    if "=" in part:
                        k, v = part.split("=", 1)
                        out[k] = v
    except OSError:
        pass
    return out


def ensure_probe():
    os.makedirs(USERDIR, exist_ok=True)
    src = os.path.join(MEIPASS, LIBNAME)
    dst = os.path.join(USERDIR, LIBNAME)
    if os.path.isfile(src):
        shutil.copy2(src, dst)
    if not os.path.isfile(dst):
        raise FileNotFoundError("probe nao encontrado: %s" % dst)
    return dst


def _version_key(path):
    m = re.search(r"v(\d+(?:\.\d+)+)", path)
    return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)


def find_game_exe():
    explicit = os.environ.get("JADE_GAME_EXE")
    if explicit and os.path.isfile(explicit):
        return explicit
    if IS_WIN:
        roots = [
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Project Jade", "Game"),
            os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Project Jade", "Game"),
            r"C:\Project Jade\Game",
        ]
    else:
        root = os.path.join(os.environ.get("WINEPREFIX", os.path.expanduser("~/.wine")),
                            "drive_c", "Project Jade", "Game")
        roots = [root]
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for cur, _, files in os.walk(root):
            if GAME_EXE_NAME in files:
                found.append(os.path.join(cur, GAME_EXE_NAME))
    if not found:
        return ""
    found.sort(key=lambda p: (_version_key(p), os.path.getmtime(p)))
    return found[-1]


def game_running():
    """Jogo OU crash handler: os dois precisam estar fechados para editar assets."""
    if IS_WIN:
        if injetar_model:
            pid, _ = injetar_model.find_game()
            if pid:
                return True
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", "IMAGENAME eq UnityCrashHandler64.exe", "/NH"],
                text=True, stderr=subprocess.DEVNULL)
            return "UnityCrashHandler64.exe" in out
        except Exception:
            return False
    try:
        out = subprocess.check_output(["ps", "-eo", "comm="], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            name = line.strip()
            if name.startswith("Project Jade MM") or name.startswith("UnityCrashHandl"):
                return True
        return False
    except Exception:
        return False


def close_games():
    """Fecha o jogo e o crash handler. Retorna os processos encontrados."""
    found = []
    if IS_WIN:
        for name in (GAME_EXE_NAME, "UnityCrashHandler64.exe"):
            subprocess.call(["taskkill", "/F", "/IM", name],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            found.append(name)
    else:
        try:
            out = subprocess.check_output(["ps", "-eo", "pid=,comm="], text=True,
                                          stderr=subprocess.DEVNULL)
        except Exception:
            return found
        pids = []
        for line in out.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) != 2:
                continue
            name = parts[1]
            if name.startswith("Project Jade MM") or name.startswith("UnityCrashHandl"):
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
        deadline = time.time() + 5
        while time.time() < deadline and game_running():
            time.sleep(0.2)
        if game_running():
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
    deadline = time.time() + 5
    while time.time() < deadline and game_running():
        time.sleep(0.2)
    return found


def ensure_closed_cli():
    """Fecha o jogo automaticamente antes de editar assets pela linha de comando."""
    if not game_running():
        return
    log("jogo aberto: fechando automaticamente antes de editar os assets...")
    found = close_games()
    log("processos fechados: %s" % (", ".join(found) or "nenhum"))
    if game_running():
        raise RuntimeError("ainda ha jogo/UnityCrashHandler aberto; nada foi alterado")


def probe_active():
    """True se o detector desta ferramenta estiver carregado no jogo."""
    if IS_WIN:
        st = read_state()
        return st.get("ok") == "1"
    try:
        out = subprocess.check_output(["ps", "-eo", "pid=,comm="], text=True,
                                      stderr=subprocess.DEVNULL)
    except Exception:
        return False
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[1].startswith("Project Jade MM"):
            continue
        try:
            with open("/proc/%s/maps" % parts[0], "r", errors="replace") as fh:
                if "jade_model_probe" in fh.read():
                    return True
        except OSError:
            pass
    return False


def probe_env(probe_path):
    env = os.environ.copy()
    # MangoHud injeta EGL/Vulkan e deixa o jogo em tela cinza sob Wine.
    for key in ("MANGOHUD", "MANGOHUD_CONFIG", "MANGOHUD_CONFIGFILE"):
        env.pop(key, None)
    env["JADE_MODEL_CONFIG"] = CONFIG_PATH
    env["JADE_MODEL_STATE"] = STATE_PATH
    env["JADE_MODEL_LOG"] = LOG_PATH
    env.setdefault("JADE_MODEL_START_DELAY", "5")
    # No Linux o detector via LD_PRELOAD derruba o jogo sob Wine (tela cinza).
    # O launched do jogo deve ser Wine limpo; o detector so e usado no Windows.
    return env


def launch_game():
    probe = ensure_probe()
    exe = find_game_exe()
    if not exe:
        raise RuntimeError("nao achei '%s'. Defina JADE_GAME_EXE." % GAME_EXE_NAME)
    env = probe_env(probe)
    cwd = os.path.dirname(exe)
    game_log = os.path.join(USERDIR, "game.log")
    logf = open(game_log, "ab")
    if IS_WIN:
        p = subprocess.Popen([exe], cwd=cwd, env=env, stdout=logf, stderr=logf)
        logf.close()
        log("jogo iniciado (PID %d), injetando detector..." % p.pid)
        deadline = time.time() + 60
        while time.time() < deadline:
            pid, _ = injetar_model.find_game() if injetar_model else (0, None)
            if pid:
                injetar_model.inject(pid, probe)
                break
            time.sleep(1)
        else:
            raise TimeoutError("jogo nao apareceu para injecao")
    else:
        subprocess.Popen(["wine", exe], cwd=cwd, env=env,
                         stdout=logf, stderr=logf, start_new_session=True)
        logf.close()
        log("jogo iniciado (sem detector): %s" % exe)
        log("log do jogo: %s" % game_log)
    return exe


def apply_cli(args):
    cfg = load_config()
    if args.enable is not None:
        cfg["enabled"] = 1 if args.enable else 0
    if args.body_color is not None:
        cfg["body_color_id"] = args.body_color
    if args.cape_style is not None:
        cfg["cape_style"] = args.cape_style
    save_config(cfg)
    log("config salvo: %s" % json.dumps(cfg, sort_keys=True))


def print_status():
    st = read_state()
    if not st:
        log("sem estado ainda (jogo/probe nao iniciou?)")
        return
    log("jogador=%s corpo=%s capa=%s cores=%s ativo=%s detector=%s" % (
        st.get("ok", "?"), st.get("body_color_id", "?"), st.get("cape_style", "?"),
        st.get("color_count", "?"), st.get("enabled", "?"),
        "sim" if probe_active() else "nao"))
    log("estado: %s" % STATE_PATH)
    if not probe_active():
        log("detector: nao ativo (launcher do Linux usa Wine sem LD_PRELOAD)")


def run_monitor(seconds):
    end = time.time() + seconds if seconds > 0 else None
    try:
        while end is None or time.time() < end:
            print_status()
            time.sleep(3)
    except KeyboardInterrupt:
        log("encerrado")


def run_gui():
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox, scrolledtext
    except Exception as exc:
        raise RuntimeError("Tkinter indisponivel: %s. Use a interface de linha." % exc)

    cfg = load_config()
    root = tk.Tk()
    root.title("Jade Model - aparencia e modelos 3D")
    root.geometry("640x560")
    root.resizable(True, True)

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=8, pady=8)

    # ----------------aba de aparencia (existente)----------------
    tab1 = ttk.Frame(nb, padding=12)
    nb.add(tab1, text="Aparência")

    ttk.Label(tab1, text="Altera somente a aparencia local do player.").grid(
        column=0, row=0, columnspan=3, sticky="w")
    ttk.Label(tab1, text="Nada e enviado ao servidor. Use so em jogo privado.").grid(
        column=0, row=1, columnspan=3, sticky="w")

    status = tk.StringVar(value="status: aguardando...")
    ttk.Label(tab1, textvariable=status, foreground="#0a6").grid(
        column=0, row=2, columnspan=3, sticky="w", pady=(8, 4))

    active = tk.IntVar(value=cfg.get("enabled", 1))
    ttk.Checkbutton(tab1, text="Ativo", variable=active).grid(column=0, row=3, sticky="w")

    max_color = max(1, int(read_state().get("color_count", 0) or 1) - 1)
    ttk.Label(tab1, text="Cor do corpo").grid(column=0, row=4, sticky="w")
    color = tk.IntVar(value=max(0, min(cfg.get("body_color_id", 0), max_color)))
    color_scale = ttk.Scale(tab1, from_=0, to=max_color, variable=color, orient="horizontal")
    color_scale.grid(column=1, row=4, columnspan=2, sticky="ew")
    color_lbl = ttk.Label(tab1, text=str(color.get()))
    color_lbl.grid(column=3, row=4, sticky="w")

    ttk.Label(tab1, text="Estilo da capa").grid(column=0, row=5, sticky="w")
    cape = tk.IntVar(value=max(0, min(cfg.get("cape_style", 0), 7)))
    cape_scale = ttk.Scale(tab1, from_=0, to=7, variable=cape, orient="horizontal")
    cape_scale.grid(column=1, row=5, columnspan=2, sticky="ew")
    cape_lbl = ttk.Label(tab1, text=str(cape.get()))
    cape_lbl.grid(column=3, row=5, sticky="w")

    def apply_now():
        cfg2 = load_config()
        cfg2["enabled"] = active.get()
        cfg2["body_color_id"] = int(color.get())
        cfg2["cape_style"] = int(cape.get())
        save_config(cfg2)
        status.set("aplicado!")

    def start_game():
        try:
            if probe_active():
                status.set("jogo ja esta com o detector")
            elif game_running():
                status.set("feche o jogo e clique de novo")
            else:
                launch_game()
                status.set("jogo iniciado")
        except Exception as exc:
            status.set("erro: %s" % exc)

    ttk.Button(tab1, text="Aplicar", command=apply_now).grid(column=0, row=6, pady=(12, 0), sticky="w")
    ttk.Button(tab1, text="Iniciar jogo", command=start_game).grid(column=1, row=6, pady=(12, 0), sticky="w")
    ttk.Button(tab1, text="Fechar", command=root.destroy).grid(column=2, row=6, pady=(12, 0), sticky="e")

    def refresh():
        st = read_state()
        if st:
            status.set("jogador=%s corpo=%s capa=%s cores=%s det=%s" % (
                st.get("ok", "?"), st.get("body_color_id", "?"),
                st.get("cape_style", "?"), st.get("color_count", "?"),
                "sim" if probe_active() else "nao"))
            try:
                n = max(1, int(st.get("color_count", 0) or 1) - 1)
                if n != int(color_scale.cget("to")):
                    color_scale.configure(to=n)
            except Exception:
                pass
        color_lbl.config(text=str(int(color.get())))
        cape_lbl.config(text=str(int(cape.get())))
        root.after(1000, refresh)

    root.after(1000, refresh)

    # ----------------aba de modelos 3D----------------
    tab2 = ttk.Frame(nb, padding=12)
    nb.add(tab2, text="Modelos 3D")

    if model_patch is None:
        ttk.Label(tab2, text="Modulo model_patcher indisponivel.", foreground="#a00").pack(anchor="w")
        ttk.Label(tab2, text="Instale UnityPy/Pillow e refaca o executavel.").pack(anchor="w")
        root.mainloop()
        return

    ttk.Label(tab2, text="Troca de modelo 3D por edicao dos assets do Unity.",
              font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
    ttk.Label(tab2, text="O jogo e o UnityCrashHandler64.exe sao fechados automaticamente ao aplicar/restaurar.",
              foreground="#a00").pack(anchor="w", pady=(2, 8))

    targets = model_patch.list_targets()
    by_label = {t["label"]: t for t in targets}
    labels = [t["label"] for t in targets]

    ttk.Label(tab2, text="%d alvos disponiveis (mobs lidos dos assets do jogo)." % len(targets),
              foreground="#444").pack(anchor="w", pady=(0, 6))
    ttk.Label(tab2, text="Modelo que sera alterado:").pack(anchor="w")
    target_var = tk.StringVar(value=labels[0])
    target_combo = ttk.Combobox(tab2, textvariable=target_var, values=labels, state="readonly", width=42)
    target_combo.pack(anchor="w", pady=(2, 2))

    detail_var = tk.StringVar()
    def update_detail(_event=None):
        t = by_label.get(target_var.get(), targets[0])
        detail_var.set("%s  [%s]" % (t["detail"], t["kind"]))
    target_combo.bind("<<ComboboxSelected>>", update_detail)
    update_detail()
    ttk.Label(tab2, textvariable=detail_var, wraplength=590, foreground="#444").pack(anchor="w", pady=(0, 8))

    ttk.Label(tab2, text="Pasta do modelo (AssetBundle, GLB, FBX/OBJ/DAE + texturas):").pack(anchor="w")
    ttk.Label(tab2, text="Ao escolher a pasta, GLB/FBX/OBJ/DAE sao convertidos para AssetBundle automaticamente.",
              foreground="#444").pack(anchor="w", pady=(0, 2))
    folder_row = ttk.Frame(tab2)
    folder_row.pack(fill="x", pady=(2, 8))
    folder_var = tk.StringVar()
    folder_entry = ttk.Entry(folder_row, textvariable=folder_var, width=70)
    folder_entry.pack(side="left", fill="x", expand=True)

    def choose_folder():
        d = filedialog.askdirectory(title="Pasta do modelo 3D")
        if d:
            folder_var.set(d)
            start_prepare(d)
    btn_folder = ttk.Button(folder_row, text="Escolher pasta...", command=choose_folder)
    btn_folder.pack(side="right", padx=(6, 0))

    fit_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(tab2, text="Ajustar escala/posicao pelo AABB do alvo (malhas estaticas)",
                    variable=fit_var).pack(anchor="w", pady=(0, 6))

    log_box = scrolledtext.ScrolledText(tab2, height=12, state="disabled", wrap="word")
    log_box.pack(fill="both", expand=True, pady=(0, 8))

    q = queue.Queue()
    busy = {"value": False}
    btn_apply = ttk.Button(tab2, text="Aplicar modelo")
    btn_restore = ttk.Button(tab2, text="Restaurar original")
    btn_close = ttk.Button(tab2, text="Fechar", command=root.destroy)
    btn_apply.pack(side="left")
    btn_restore.pack(side="left", padx=(6, 0))
    btn_close.pack(side="right")

    def append_log(msg):
        texto = str(msg)
        log_box.configure(state="normal")
        log_box.insert("end", texto + "\n")
        log_box.see("end")
        log_box.configure(state="disabled")
        try:
            with open(GUI_MODEL_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), texto))
        except OSError:
            pass
        log("[modelo] %s" % texto)

    def set_busy(value):
        busy["value"] = value
        state = "disabled" if value else "normal"
        btn_apply.configure(state=state)
        btn_restore.configure(state=state)
        btn_folder.configure(state=state)
        folder_entry.configure(state=state)
        target_combo.configure(state="disabled" if value else "readonly")

    def poll_queue():
        while True:
            try:
                item = q.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, tuple) and item and item[0] == "__DONE__":
                append_log(item[1])
                if str(item[1]).startswith("ERRO:"):
                    messagebox.showerror("Modelo 3D", str(item[1]))
                set_busy(False)
            else:
                append_log(item)
        root.after(200, poll_queue)

    def start_prepare(folder):
        """Converte a pasta escolhida para AssetBundle antes de aplicar."""
        if busy["value"]:
            return
        folder = (folder or "").strip()
        if not folder or not os.path.isdir(folder):
            if folder:
                append_log("ERRO: pasta nao encontrada: %s" % folder)
            return
        set_busy(True)
        append_log("== preparar pasta: %s" % folder)

        def worker():
            try:
                bundle = model_patch.prepare_model_folder(folder, lambda msg: q.put(msg))
                q.put(("__DONE__", "OK: pasta pronta. AssetBundle: %s" % bundle))
            except Exception as exc:
                q.put(("__DONE__", "ERRO: %s" % exc))

        threading.Thread(target=worker, daemon=True).start()

    folder_entry.bind("<Return>", lambda _event: start_prepare(folder_var.get()))

    def selected_id():
        return by_label.get(target_var.get(), targets[0])["id"]

    def ensure_games_closed(operation):
        if not game_running():
            return True
        append_log("jogo aberto: fechando automaticamente antes de %s..." % operation)
        try:
            found = close_games()
            append_log("processos fechados: %s" % (", ".join(found) or "nenhum"))
        except Exception as exc:
            append_log("ERRO ao fechar jogos: %s" % exc)
            messagebox.showerror("Modelo 3D", "Nao foi possivel fechar o jogo: %s" % exc)
            return False
        if game_running():
            append_log("ERRO: ainda ha processo do jogo aberto; nada foi alterado.")
            messagebox.showerror("Modelo 3D", "Ainda ha um processo do jogo aberto.")
            return False
        return True

    def do_apply():
        if busy["value"]:
            return
        folder = folder_var.get().strip()
        target = selected_id()
        if not folder or not os.path.isdir(folder):
            append_log("ERRO: pasta de modelo invalida: %s" % (folder or "(vazia)"))
            messagebox.showerror("Modelo 3D", "Escolha uma pasta de modelo valida.")
            return
        if not ensure_games_closed("aplicar modelo"):
            return
        set_busy(True)
        append_log("== aplicar: alvo=%s pasta=%s" % (target, folder))

        def progress(msg):
            q.put(msg)

        def worker():
            try:
                res = model_patch.apply_model(folder, target, progress,
                                              fit=fit_var.get())
                q.put(("__DONE__", "OK: modelo aplicado. Reinicie o jogo para ver a alteracao. "
                       "Ficheiros: %s" % ", ".join(
                           os.path.basename(p) for p in res["files"])))
            except Exception as exc:
                q.put(("__DONE__", "ERRO: %s" % exc))

        threading.Thread(target=worker, daemon=True).start()

    def do_restore():
        if busy["value"]:
            return
        target = selected_id()
        if not messagebox.askyesno("Modelo 3D", "Restaurar o original de '%s'?" % target):
            return
        if not ensure_games_closed("restaurar original"):
            return
        set_busy(True)
        append_log("== restaurar: %s" % target)

        def worker():
            try:
                paths = model_patch.restore_model(target, lambda m: q.put(m))
                q.put(("__DONE__", "OK: restaurado %s" % ", ".join(os.path.basename(p) for p in paths)))
            except Exception as exc:
                q.put(("__DONE__", "ERRO: %s" % exc))

        threading.Thread(target=worker, daemon=True).start()

    btn_apply.configure(command=do_apply)
    btn_restore.configure(command=do_restore)
    poll_queue()
    root.mainloop()


def main():
    global injetar_model
    parser = argparse.ArgumentParser(description="Ferramenta separada de aparencia do player")
    parser.add_argument("--body-color", type=int, help="id da cor do corpo (-1 = nao alterar)")
    parser.add_argument("--cape-style", type=int, help="estilo da capa (-1 = nao alterar)")
    parser.add_argument("--enable", dest="enable", action="store_true", help="ativa a aplicacao")
    parser.add_argument("--disable", dest="enable", action="store_false", help="desativa a aplicacao")
    parser.set_defaults(enable=None)
    parser.add_argument("--status", action="store_true", help="mostra o estado atual")
    parser.add_argument("--start-game", action="store_true", help="inicia o jogo com o detector")
    parser.add_argument("--no-game", action="store_true", help="nao inicia o jogo")
    parser.add_argument("--monitor", type=int, default=0, metavar="SEG",
                        help="fica mostrando o estado por SEG segundos (0 = infinito)")
    parser.add_argument("--gui", action="store_true", help="abre interface grafica")
    parser.add_argument("--list-models", action="store_true", help="lista os modelos 3D que podem ser alterados")
    parser.add_argument("--model-folder", metavar="PASTA", help="pasta do modelo 3D para aplicar")
    parser.add_argument("--model-target", metavar="ALVO",
                        help="alvo do modelo 3D (use --list-models para ver todos)")
    parser.add_argument("--no-fit", action="store_true",
                        help="nao ajustar escala/posicao pelo AABB do alvo")
    parser.add_argument("--restore-model", metavar="ALVO",
                        help="restaura o modelo original de um alvo")
    args = parser.parse_args()

    ensure_dirs()
    try:
        ensure_probe()
    except Exception as exc:
        log("aviso: nao foi possivel extrair o detector: %s" % exc)
    if not os.path.isfile(CONFIG_PATH):
        save_config(load_config())

    if args.list_models:
        if model_patch is None:
            raise RuntimeError("model_patcher indisponivel neste executavel")
        for t in model_patch.list_targets():
            print("%-8s %-24s %s" % (t["id"], t["label"], t["detail"]))
        return

    if args.restore_model:
        if model_patch is None:
            raise RuntimeError("model_patcher indisponivel neste executavel")
        ensure_closed_cli()
        model_patch.restore_model(args.restore_model, log)
        return

    if args.model_folder or args.model_target:
        if model_patch is None:
            raise RuntimeError("model_patcher indisponivel neste executavel")
        if not args.model_folder or not args.model_target:
            raise RuntimeError("use --model-folder PASTA --model-target alvo")
        ensure_closed_cli()
        model_patch.apply_model(args.model_folder, args.model_target, log,
                                fit=not args.no_fit)
        return

    if args.body_color is not None or args.cape_style is not None or args.enable is not None:
        apply_cli(args)

    if args.gui:
        run_gui()
        return

    if args.start_game or (not args.no_game and not game_running()):
        launch_game()

    if args.status or args.monitor:
        if args.status and not args.monitor:
            print_status()
        else:
            run_monitor(args.monitor)
        return

    print_status()
    log("dica: --gui abre a interface; --body-color N --cape-style N aplica via linha.")


if __name__ == "__main__":
    main()
