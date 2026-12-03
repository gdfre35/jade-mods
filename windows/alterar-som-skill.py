#!/usr/bin/env python3
"""Altera o som (e opcoes) de cada skill no skill-sounds.json.

Uso rapido:
    python3 alterar-som-skill.py warden.steel_chains sons/steel_chains.wav
    python3 alterar-som-skill.py warden.whirlwind sons/giro.wav --volume 0.9 --cooldown 300
    python3 alterar-som-skill.py --list

Sem argumentos, abre um menu interativo.
O daemon recarrega o JSON automaticamente quando o arquivo muda.
"""

import argparse
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.environ.get("JADE_SOUND_CONFIG", os.path.join(BASE, "skill-sounds.json"))


def load_config():
    with open(CONFIG, "r", encoding="utf-8") as fh:
        return json.load(fh)


def save_config(data):
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, CONFIG)


def as_dict(entry):
    if isinstance(entry, dict):
        return dict(entry)
    return {"file": entry if isinstance(entry, str) else ""}


def describe(key, entry):
    d = as_dict(entry)
    parts = [d.get("file", "?")]
    if "volume" in d:
        parts.append(f"vol={d['volume']}")
    if "cooldown_ms" in d:
        parts.append(f"cd={d['cooldown_ms']}ms")
    return f"{key:28} -> {' | '.join(parts)}"


def list_skills(data):
    sounds = data.get("sounds", {})
    for i, (key, entry) in enumerate(sounds.items(), 1):
        print(f" {i:2}. {describe(key, entry)}")


def list_files():
    folder = os.path.join(BASE, "sons")
    files = []
    if os.path.isdir(folder):
        exts = (".wav", ".wave", ".mp3", ".ogg", ".oga", ".flac",
                ".m4a", ".aac", ".wma", ".opus")
        files = sorted(f for f in os.listdir(folder) if f.lower().endswith(exts))
    for i, name in enumerate(files, 1):
        print(f" {i:2}. {name}")
    return files


def resolve_path(value):
    if os.path.isabs(value):
        return value
    candidate = os.path.join(BASE, value)
    if os.path.isfile(candidate):
        return value
    candidate_sons = os.path.join(BASE, "sons", value)
    if os.path.isfile(candidate_sons):
        return os.path.join("sons", value)
    return value  # deixa o daemon avisar se nao existir


def apply(data, skill, file, volume, cooldown):
    sounds = data.setdefault("sounds", {})
    entry = as_dict(sounds.get(skill, ""))
    if file is not None:
        entry["file"] = resolve_path(file)
    if volume is not None:
        entry["volume"] = volume
    if cooldown is not None:
        entry["cooldown_ms"] = cooldown
    # Mantem o formato curto quando so o arquivo foi alterado.
    if set(entry) == {"file"}:
        sounds[skill] = entry["file"]
    else:
        sounds[skill] = entry
    save_config(data)
    print("Atualizado:", describe(skill, sounds[skill]))


def interactive(data):
    list_skills(data)
    keys = list(data.get("sounds", {}).keys())
    while True:
        choice = input("\nNumero da skill (0 para sair): ").strip()
        if choice in ("", "0", "q"):
            return
        try:
            idx = int(choice) - 1
            if idx < 0 or idx >= len(keys):
                raise ValueError
        except ValueError:
            print("Numero invalido.")
            continue
        skill = keys[idx]
        print("\nSkills:", skill)
        print("Arquivos disponiveis em sons/:")
        files = list_files()
        value = input("Numero do arquivo ou caminho (Enter = manter): ").strip()
        file = None
        if value:
            try:
                n = int(value) - 1
                if 0 <= n < len(files):
                    file = os.path.join("sons", files[n])
                else:
                    file = value
            except ValueError:
                file = value
        vol = input("Volume 0.0-1.0 (Enter = manter): ").strip()
        cd = input("Cooldown em ms (Enter = manter): ").strip()
        volume = float(vol) if vol else None
        cooldown = int(cd) if cd else None
        if volume is not None and not 0.0 <= volume <= 1.0:
            print("Volume fora do intervalo 0.0-1.0; ignorado.")
            volume = None
        apply(data, skill, file, volume, cooldown)


def main():
    parser = argparse.ArgumentParser(description="Troca o som de cada skill do Project Jade")
    parser.add_argument("skill", nargs="?", help="ex.: warden.steel_chains")
    parser.add_argument("file", nargs="?", help="ex.: sons/minha_skill.wav")
    parser.add_argument("--volume", type=float, help="volume desta skill (0.0 a 1.0)")
    parser.add_argument("--cooldown", type=int, help="cooldown desta skill em ms")
    parser.add_argument("--list", action="store_true", help="mostra a configuracao atual")
    args = parser.parse_args()

    data = load_config()
    if args.list:
        list_skills(data)
        return
    if not args.skill:
        interactive(data)
        return
    if args.volume is not None and not 0.0 <= args.volume <= 1.0:
        parser.error("volume deve estar entre 0.0 e 1.0")
    apply(data, args.skill, args.file, args.volume, args.cooldown)


if __name__ == "__main__":
    main()
