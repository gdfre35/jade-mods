#!/usr/bin/env python3
"""Daemon de som do mod Project Jade — Linux/Wine e Windows.

Recebe eventos {"skill": "...", "slot": N, "source": "..."} do detector e toca
o audio configurado, FORA do processo do jogo (nenhuma API do Unity na thread
injetada).

Transporte:
  Linux : socket UNIX datagram /tmp/jade-sound.sock + UDP 127.0.0.1:49777
  Windows: UDP 127.0.0.1:49777

Audio:
  WAV  : paplay/aplay (Linux) ou winsound (Windows)
  MP3 e outros: decodificados para WAV com ffmpeg (ou mpg123 no Linux) antes de tocar
"""

import json
import os
import select
import signal
import socket
import subprocess
import sys
import threading
import time

IS_WIN = sys.platform == "win32"
BASE = os.environ.get("JADE_SOUND_BASE", os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("JADE_SOUND_PORT", "49777"))
SOCKET_PATH = os.environ.get("JADE_SOUND_SOCKET", "/tmp/jade-sound.sock")
CONFIG_PATH = os.environ.get("JADE_SOUND_CONFIG", os.path.join(BASE, "skill-sounds.json"))
if IS_WIN:
    _tmp = os.environ.get("TEMP") or os.environ.get("TMP") or BASE
    LOG_PATH = os.environ.get("JADE_SOUND_DAEMON_LOG", os.path.join(_tmp, "jade_sound_daemon.log"))
else:
    LOG_PATH = os.environ.get("JADE_SOUND_DAEMON_LOG", "/tmp/opencode/jade_sound_daemon.log")

DEFAULT_CONFIG = {
    "volume": 0.7,
    "cooldown_ms": 150,
    "global_cooldown_ms": 60,
    "max_parallel": 4,
    "sounds": {"*": "sons/beep.wav"},
}

_config = dict(DEFAULT_CONFIG)
_config_mtime = 0
_last_play = {}
_last_global = 0.0
_sem = threading.Semaphore(max(1, int(DEFAULT_CONFIG["max_parallel"])))
_reload = threading.Event()
_scaled_cache = {}
_decode_cache = {}
_linux_player = None
_decoder = None
WAV_EXT = {".wav", ".wave"}
SUPPORTED_EXT = WAV_EXT | {".mp3", ".ogg", ".oga", ".flac", ".m4a", ".aac", ".wma", ".opus"}


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG_PATH) or ".", exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def load_config():
    global _config, _config_mtime, _sem
    try:
        mtime = os.path.getmtime(CONFIG_PATH)
    except OSError as exc:
        log(f"config indisponivel ({exc}); usando padrao")
        return
    if mtime == _config_mtime:
        return
    with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    merged = dict(DEFAULT_CONFIG)
    merged.update(data)
    merged["sounds"] = dict(DEFAULT_CONFIG["sounds"])
    merged["sounds"].update(data.get("sounds", {}))
    _config = merged
    _config_mtime = mtime
    _sem = threading.Semaphore(max(1, int(merged.get("max_parallel", 4))))
    _scaled_cache.clear()
    _decode_cache.clear()
    log(f"config carregada: {CONFIG_PATH} ({len(merged['sounds'])} entradas)")


def normalize_entry(entry):
    """Aceita 'sons/x.wav' ou {'file':..., 'volume':..., 'cooldown_ms':...}."""
    if isinstance(entry, str):
        return {"file": entry}
    if isinstance(entry, dict):
        out = {"file": entry.get("file") or entry.get("path") or ""}
        for key in ("volume", "cooldown_ms"):
            if key in entry:
                out[key] = entry[key]
        return out
    return {"file": ""}


def resolve_sound(event):
    sounds = _config.get("sounds", {})
    skill = str(event.get("skill", ""))
    slot = event.get("slot")
    candidates = [skill]
    if slot is not None:
        candidates.append(f"slot:{slot}")
    candidates.append("*")
    for key in candidates:
        if key in sounds:
            entry = normalize_entry(sounds[key])
            path = entry.get("file", "")
            if not path:
                continue
            if not os.path.isabs(path):
                path = os.path.join(BASE, path)
            entry["file"] = path
            return key, entry
    return None, None


def find_decoder():
    """Localiza um decodificador de audio para formatos nao-WAV."""
    global _decoder
    if _decoder is not None:
        return _decoder
    import shutil
    if shutil.which("ffmpeg"):
        _decoder = "ffmpeg"
    elif not IS_WIN and shutil.which("mpg123"):
        _decoder = "mpg123"
    else:
        _decoder = ""
        log("AVISO: ffmpeg nao encontrado — arquivos MP3/OGG/FLAC nao tocarao. "
            "Instale o ffmpeg (https://ffmpeg.org) e reinicie o daemon.")
    return _decoder


def decode_to_wav(path):
    """Converte MP3/OGG/FLAC/etc para WAV temporario em cache."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    key = (path, mtime)
    if key in _decode_cache and os.path.isfile(_decode_cache[key]):
        return _decode_cache[key]

    decoder = find_decoder()
    if not decoder:
        return None
    tmpdir = os.environ.get("TEMP") if IS_WIN else "/tmp"
    out = os.path.join(tmpdir or ".", f"jade_dec_{abs(hash(key)) % 1000000}.wav")
    try:
        if decoder == "ffmpeg":
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", path,
                   "-acodec", "pcm_s16le", out]
        else:
            cmd = ["mpg123", "-q", "-w", out, path]
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, timeout=30)
        if proc.returncode != 0 or not os.path.isfile(out):
            err = proc.stderr.decode("utf-8", "replace").strip()
            log(f"falha ao decodificar {os.path.basename(path)}: {err}")
            return None
        _decode_cache[key] = out
        log(f"decodificado: {os.path.basename(path)} -> WAV")
        return out
    except Exception as exc:
        log(f"erro ao decodificar {os.path.basename(path)}: {exc}")
        return None


def prepare_audio(path, volume):
    """Retorna (arquivo_wav, volume_para_o_player)."""
    ext = os.path.splitext(path)[1].lower()
    wav = decode_to_wav(path) if ext not in WAV_EXT else path
    if not wav:
        return None, volume
    # winsound nao aceita volume: aplicamos gravando outro WAV.
    if IS_WIN and volume < 0.999:
        return _scaled_wav(wav, volume), 1.0
    return wav, volume


def _scaled_wav(path, volume):
    """WAV com volume ajustado (necessario porque winsound nao tem volume)."""
    if volume >= 0.999:
        return path
    key = (path, round(volume, 2))
    if key in _scaled_cache:
        return _scaled_cache[key]
    import wave
    try:
        with wave.open(path, "rb") as w:
            params = w.getparams()
            frames = bytearray(w.readframes(w.getnframes()))
        width = params.getsampwidth()
        if width == 2:
            for i in range(0, len(frames) - 1, 2):
                v = int.from_bytes(frames[i:i + 2], "little", signed=True)
                frames[i:i + 2] = int(v * volume).to_bytes(2, "little", signed=True)
        elif width == 1:
            for i in range(len(frames)):
                frames[i] = max(0, min(255, int((frames[i] - 128) * volume) + 128))
        else:
            return path
        out = os.path.join(
            os.environ.get("TEMP") or BASE,
            f"jade_vol_{abs(hash(key)) % 1000000}_{int(volume * 100)}.wav",
        )
        with wave.open(out, "wb") as w:
            w.setparams(params)
            w.writeframes(bytes(frames))
        _scaled_cache[key] = out
        return out
    except Exception:
        return path


def play(path, volume):
    if not path or not os.path.isfile(path):
        log(f"arquivo de som nao encontrado: {path}")
        return
    volume = max(0.0, min(1.0, volume))
    wav, play_volume = prepare_audio(path, volume)
    if not wav:
        log(f"nao foi possivel preparar o audio: {path}")
        return
    with _sem:
        try:
            if IS_WIN:
                import winsound
                winsound.PlaySound(
                    wav,
                    winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
                )
            else:
                global _linux_player
                if _linux_player is None:
                    import shutil
                    _linux_player = "paplay" if shutil.which("paplay") else "aplay"
                args = ([_linux_player, f"--volume={int(play_volume * 65536)}", wav]
                        if _linux_player == "paplay" else [_linux_player, wav])
                proc = subprocess.Popen(
                    args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
                )
                _, err = proc.communicate(timeout=10)
                if proc.returncode != 0:
                    log(f"{_linux_player} falhou: {err.decode('utf-8', 'replace').strip()}")
        except FileNotFoundError:
            log("player de audio nao encontrado")
        except subprocess.TimeoutExpired:
            proc.kill()
            log("player de audio excedeu o timeout")
        except Exception as exc:
            log(f"erro ao tocar audio: {exc}")


def handle(data):
    global _last_global
    try:
        event = json.loads(data.decode("utf-8", "replace"))
    except Exception as exc:
        log(f"evento invalido: {exc}")
        return
    load_config()
    key, entry = resolve_sound(event)
    if not key:
        log(f"skill sem som configurado: {event.get('skill')} slot={event.get('slot')}")
        return
    now = time.monotonic()
    cooldown = float(entry.get("cooldown_ms", _config.get("cooldown_ms", 150))) / 1000.0
    global_cooldown = float(_config.get("global_cooldown_ms", 60)) / 1000.0
    if now - _last_play.get(key, 0.0) < cooldown:
        return
    if now - _last_global < global_cooldown:
        return
    _last_play[key] = now
    _last_global = now
    volume = float(entry.get("volume", _config.get("volume", 0.7)))
    path = entry["file"]
    log(f"tocando {key}: {os.path.basename(path)} vol={volume:.2f} "
        f"(skill={event.get('skill', '?')}, origem={event.get('source', '?')})")
    threading.Thread(target=play, args=(path, volume), daemon=True).start()


def main():
    load_config()
    if not IS_WIN and threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGHUP, lambda *_: _reload.set())

    socks = []
    if not IS_WIN:
        try:
            os.unlink(SOCKET_PATH)
        except FileNotFoundError:
            pass
        try:
            usock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            usock.bind(SOCKET_PATH)
            os.chmod(SOCKET_PATH, 0o666)
            socks.append(usock)
            log(f"ouvindo em {SOCKET_PATH}")
        except OSError as exc:
            log(f"socket UNIX indisponivel ({exc}); usando somente UDP")

    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if not IS_WIN:  # no Windows, SO_REUSEADDR permitiria dois daemons na mesma porta
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        udp.bind(("127.0.0.1", PORT))
    except OSError as exc:
        log(f"porta UDP {PORT} em uso (daemon ja rodando?): {exc}")
        return
    socks.append(udp)
    log(f"ouvindo em UDP 127.0.0.1:{PORT}")

    try:
        while True:
            if _reload.is_set():
                _reload.clear()
                global _config_mtime
                _config_mtime = 0
                load_config()
            try:
                readable, _, _ = select.select(socks, [], [], 0.5)
            except OSError as exc:
                log(f"select falhou: {exc}")
                continue
            for s in readable:
                try:
                    data, _ = s.recvfrom(4096)
                except OSError as exc:
                    log(f"recv falhou: {exc}")
                    continue
                handle(data)
    except KeyboardInterrupt:
        pass
    finally:
        for s in socks:
            s.close()
        if not IS_WIN:
            try:
                os.unlink(SOCKET_PATH)
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
