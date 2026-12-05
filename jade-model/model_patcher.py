#!/usr/bin/env python3
"""Troca de modelos 3D por edicao dos assets do Project Jade.

Nao depende do bot nem do mod de som. Feche o jogo e o UnityCrashHandler64.exe
antes de chamar apply_model()/restore_model().
"""

import array
import base64
import copy
import glob
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

# bibliotecas de terceiros empacotadas junto da ferramenta (ex.: pyfqmr)
_VENDOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
if os.path.isdir(_VENDOR) and _VENDOR not in sys.path:
    sys.path.insert(0, _VENDOR)

IS_WIN = sys.platform == "win32"

PROTECTED_TEXTURES = {
    # fonts / textos do jogo - nunca podem ser sobrescritas
    36, 49, 60, 63, 64,
}

MODEL_EXTS = (".glb", ".fbx", ".obj", ".dae")
TEXTURE_EXTS = (".png", ".jpg", ".jpeg", ".tga", ".psd")
BUNDLE_EXTS = (".bundle", ".assetbundle", ".unitybundle")
SKIP_DIRS = {"Library", "Temp", "Logs", "obj", "Build", "build", ".git", "__pycache__"}

MOB_PREFIX = "mob:"
_MOB_CACHE = {}
_SCRIPT_CACHE = {}


# Alvos fixos. Os mobs são descobertos nos assets (ver _discover_mobs()).
TARGETS = {
    "player": {
        "label": "Jogador (Mesh_Body)",
        "detail": "Corpo do player. Aceita bundle com esqueleto; se a malha for estatica, os bindposes do jogo sao copiados (animacao pode nao acompanhar).",
        "kind": "skinned",
        "file": "sharedassets0.assets",
        "mesh_id": 69,
        "renderer_ids": (1319, 1321),
        "material_ids": (21, 25),
        "mode": "inplace",
    },
    "crow": {
        "label": "Crow (corvo)",
        "detail": "Corvo do tutorial/inimigos. Mesh 66 e material 7; afeta todos os corvos.",
        "kind": "static",
        "file": "sharedassets0.assets",
        "mesh_id": 66,
        "renderer_ids": (1127, 1128, 1154),
        "material_ids": (7,),
        "mode": "inplace",
    },
    "dummy": {
        "label": "Dummy de treino",
        "detail": "Bones de treino (Lv.10/Attacker). Nao altera os monstros BaseHuman.",
        "kind": "static",
        "file": "sharedassets0.assets",
        "mode": "dedicated",
        "mesh_filters": (1216, 1241),
        "renderers": (1140, 1165),
        "template_material": 23,
        "level_file": "level4",
        "level_mesh_filters": (2704, 2705),
        "level_renderers": (2063, 2064),
    },
}


def _unitypy():
    try:
        import UnityPy
        return UnityPy
    except Exception as exc:
        raise RuntimeError("UnityPy nao instalado: %s" % exc)


def _pptr_cls():
    from UnityPy.classes.PPtr import PPtr
    return PPtr


def _game_data_dir():
    """Localiza a pasta Data da maior versao instalada do jogo."""
    explicit = os.environ.get("JADE_GAME_DATA")
    if explicit and os.path.isdir(explicit):
        return explicit
    if IS_WIN:
        roots = [
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Project Jade", "Game"),
            os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                         "Project Jade", "Game"),
            r"C:\Project Jade\Game",
        ]
    else:
        roots = [os.path.join(os.environ.get("WINEPREFIX", os.path.expanduser("~/.wine")),
                              "drive_c", "Project Jade", "Game")]
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for cur, _, files in os.walk(root):
            if "Project Jade MMO_Data" in files or os.path.isdir(os.path.join(cur, "Project Jade MMO_Data")):
                data = os.path.join(cur, "Project Jade MMO_Data")
                if os.path.isdir(data):
                    found.append(data)
    if not found:
        raise RuntimeError("pasta 'Project Jade MMO_Data' nao encontrada. Defina JADE_GAME_DATA.")

    def key(p):
        m = re.search(r"v(\d+(?:\.\d+)+)", p)
        return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)

    found.sort(key=key)
    return found[-1]


def _unique(values):
    out = []
    for v in values:
        if v not in out:
            out.append(v)
    return out


def _path_id(value):
    """Extrai m_PathID de PPtr, ComponentPair, dict ou inteiro."""
    if value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, dict):
        if "m_PathID" in value:
            return _path_id(value["m_PathID"])
        for key in ("component", "child", "father", "m_GameObject"):
            if key in value:
                return _path_id(value[key])
        return None
    for attr in ("m_PathID", "component", "child", "father", "m_GameObject"):
        found = getattr(value, attr, None)
        if found is not None:
            return _path_id(found)
    return None


def _ptr_file(value):
    if isinstance(value, dict):
        return int(value.get("m_FileID", 0) or 0)
    return int(getattr(value, "m_FileID", 0) or 0)


def _read_obj(objs, path_id):
    try:
        return objs[path_id].read(check_read=False)
    except Exception:
        return None


def _obj_name(objs, path_id):
    obj = _read_obj(objs, path_id)
    return getattr(obj, "m_Name", "") if obj is not None else ""


def _align4(pos):
    return (pos + 3) & ~3


def _read_string(raw, pos):
    """String serializada do C#: int32 tamanho + bytes + padding."""
    size = struct.unpack_from("<i", raw, pos)[0]
    if size < 0 or size > 8192 or pos + 4 + size > len(raw):
        raise ValueError("string invalida no offset %d (tam=%d)" % (pos, size))
    text = raw[pos + 4:pos + 4 + size].decode("utf-8", "replace")
    return text, _align4(pos + 4 + size)


def _script_classes(data_dir):
    if data_dir in _SCRIPT_CACHE:
        return _SCRIPT_CACHE[data_dir]
    classes = {}
    path = os.path.join(data_dir, "globalgamemanagers.assets")
    if os.path.isfile(path):
        try:
            env = _unitypy().load(path)
            classes = {o.path_id: getattr(o.read(), "m_ClassName", "")
                       for o in env.objects if o.type.name == "MonoScript"}
            _close_env_streams(env)
        except Exception:
            classes = {}
    _SCRIPT_CACHE[data_dir] = classes
    return classes


def _components(objs, gameobject_id):
    obj = _read_obj(objs, gameobject_id)
    result = []
    for comp in getattr(obj, "m_Component", []) or []:
        path_id = _path_id(comp)
        if path_id in objs:
            result.append(path_id)
    return result


def _child_transforms(objs, gameobject_id):
    transform = next((cid for cid in _components(objs, gameobject_id)
                      if objs[cid].type.name in ("Transform", "RectTransform")), None)
    if transform is None:
        return []
    obj = _read_obj(objs, transform)
    return [_path_id(c) for c in getattr(obj, "m_Children", []) or []
            if _path_id(c) in objs]


def _scan_visual(objs, root_id, file_ids=None):
    """Coleta mesh/renderers/materiais de um GameObject 'Visual' e seus filhos."""
    meshes, filters, holders, renderers, materials = [], [], [], [], []
    skinned = False

    def allowed(ptr):
        return file_ids is None or _ptr_file(ptr) in file_ids

    seen, stack = set(), [root_id]
    while stack:
        go = stack.pop()
        if go in seen or go not in objs:
            continue
        seen.add(go)
        for cid in _components(objs, go):
            typ = objs[cid].type.name
            obj = _read_obj(objs, cid) or {}
            if typ in ("MeshFilter", "SkinnedMeshRenderer"):
                holders.append(cid)
                if typ == "MeshFilter":
                    filters.append(cid)
                mesh = getattr(obj, "m_Mesh", None)
                if mesh is not None and allowed(mesh):
                    mid = _path_id(mesh)
                    if mid:
                        meshes.append(mid)
            if typ in ("MeshRenderer", "SkinnedMeshRenderer"):
                renderers.append(cid)
                for mat in getattr(obj, "m_Materials", []) or []:
                    if allowed(mat):
                        mid = _path_id(mat)
                        if mid:
                            materials.append(mid)
                if typ == "SkinnedMeshRenderer":
                    skinned = True
        for transform in _child_transforms(objs, go):
            obj = _read_obj(objs, transform) or {}
            child = _path_id(getattr(obj, "m_GameObject", None))
            if child:
                stack.append(child)

    return {
        "mesh_ids": _unique(meshes),
        "mesh_filters": _unique(filters),
        "mesh_holders": _unique(holders),
        "renderers": _unique(renderers),
        "materials": _unique(materials),
        "skinned": skinned,
    }


def _jade_monster_refs(raw, objs, enemy_ids, file_ids):
    """Achata o MonoBehaviour JadeMonster e acha EnemyData + GameObject Visual."""
    enemy_id = visual_id = None
    enemy_at = -1
    for pos in range(0, len(raw) - 8, 4):
        file_id, path_id = struct.unpack_from("<ii", raw, pos)
        if enemy_id is None and path_id in enemy_ids and file_id in file_ids:
            enemy_id, enemy_at = path_id, pos
        elif (enemy_id is not None and pos > enemy_at and file_id == 0 and
              path_id in objs and objs[path_id].type.name == "GameObject" and
              _obj_name(objs, path_id) == "Visual"):
            visual_id = path_id
            break
    return enemy_id, visual_id


def _discover_mobs():
    """Lê EnemyData/JadeMonster dos assets e devolve um alvo por mob."""
    data_dir = _game_data_dir()
    if data_dir in _MOB_CACHE:
        return _MOB_CACHE[data_dir]

    UnityPy = _unitypy()
    main_path = os.path.join(data_dir, "sharedassets0.assets")
    mobs = {}
    if os.path.isfile(main_path):
        scripts = _script_classes(data_dir)
        enemy_scripts = {pid for pid, cls in scripts.items() if cls == "EnemyData"}
        monster_scripts = {pid for pid, cls in scripts.items() if cls == "JadeMonster"}

        env = UnityPy.load(main_path)
        objs = {o.path_id: o for o in env.objects}

        enemies = {}
        for obj in env.objects:
            if obj.type.name != "MonoBehaviour":
                continue
            tree = obj.read_typetree(check_read=False)
            if _path_id(tree.get("m_Script")) not in enemy_scripts:
                continue
            obj_name = tree.get("m_Name") or ""
            raw = obj.get_raw_data()
            name_bytes = obj_name.encode("utf-8")
            at = raw.find(name_bytes) if obj_name else -1
            if at < 0:
                continue
            try:
                enemy_id, pos = _read_string(raw, _align4(at + len(name_bytes)))
                display, _ = _read_string(raw, pos)
            except Exception:
                continue
            enemies[obj.path_id] = (obj_name, enemy_id, display)

        visuals = {}
        if enemies and monster_scripts:
            for obj in env.objects:
                if obj.type.name != "MonoBehaviour":
                    continue
                tree = obj.read_typetree(check_read=False)
                if _path_id(tree.get("m_Script")) not in monster_scripts:
                    continue
                enemy_id, visual_id = _jade_monster_refs(
                    obj.get_raw_data(), objs, set(enemies), {0})
                if enemy_id and visual_id:
                    visuals[enemy_id] = _scan_visual(objs, visual_id)
        _close_env_streams(env)

        # Cenas podem ter monstros posicionados (ex.: dummies de level4).
        level_entries = {}
        for fn in sorted(os.listdir(data_dir)):
            if not fn.startswith("level") or fn.endswith(".resS") or ".pre" in fn:
                continue
            level_path = os.path.join(data_dir, fn)
            if not os.path.isfile(level_path) or not monster_scripts:
                continue
            try:
                level_env = UnityPy.load(level_path)
            except Exception:
                continue
            level_objs = {o.path_id: o for o in level_env.objects}
            external = set()
            for idx, item in enumerate(level_env.assets[0].externals, 1):
                if str(getattr(item, "path", "")).endswith("sharedassets0.assets"):
                    external.add(idx)
            if external:
                for obj in level_env.objects:
                    if obj.type.name != "MonoBehaviour":
                        continue
                    tree = obj.read_typetree(check_read=False)
                    if _path_id(tree.get("m_Script")) not in monster_scripts:
                        continue
                    enemy_id, visual_id = _jade_monster_refs(
                        obj.get_raw_data(), level_objs, set(enemies), external)
                    if not enemy_id or not visual_id:
                        continue
                    scan = _scan_visual(level_objs, visual_id, external)
                    if not scan["renderers"] and not scan["mesh_ids"]:
                        continue
                    level_entries.setdefault(enemy_id, []).append({
                        "file": fn,
                        "mesh_filters": scan["mesh_holders"],
                        "renderers": scan["renderers"],
                    })
            _close_env_streams(level_env)

        used = set()
        for enemy_path in sorted(enemies, key=lambda p: (enemies[p][2] or "").lower()):
            obj_name, enemy_id, display = enemies[enemy_path]
            scan = visuals.get(enemy_path, {"mesh_ids": [], "mesh_filters": [],
                                            "mesh_holders": [], "renderers": [],
                                            "materials": [], "skinned": False})
            base = MOB_PREFIX + (enemy_id or re.sub(r"\W+", "", display or obj_name).lower()
                                 or str(enemy_path))
            target_id = base
            suffix = 2
            while target_id in used:
                target_id = "%s-%d" % (base, suffix)
                suffix += 1
            used.add(target_id)
            label = (display or obj_name or "Mob").strip()
            if label in ("?", ""):
                label = obj_name or enemy_id
            mesh_id = scan["mesh_ids"][0] if scan["mesh_ids"] else 70
            material_id = scan["materials"][0] if scan["materials"] else 23
            mobs[target_id] = {
                "label": "%s (mob)" % label,
                "detail": "EnemyData %d | %s | renderer %s | malha original %d" % (
                    enemy_path, enemy_id or "-",
                    ",".join(map(str, scan["renderers"][:3])) or "-", mesh_id),
                "kind": "skinned" if scan["skinned"] else "static",
                "file": "sharedassets0.assets",
                "mode": "dedicated",
                "mesh_id": mesh_id,
                "mesh_filters": scan["mesh_holders"],
                "renderers": scan["renderers"],
                "template_material": material_id,
                "levels": level_entries.get(enemy_path, []),
                "enemy_id": enemy_id,
                "enemy_path_id": enemy_path,
                "dynamic": True,
            }

    _MOB_CACHE[data_dir] = mobs
    return mobs


def _backup_suffix(name):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def target_info(name):
    if name in TARGETS:
        return TARGETS[name]
    mobs = _discover_mobs()
    if name in mobs:
        return mobs[name]
    raise RuntimeError("alvo desconhecido: %s (use --list-models)" % name)


def list_targets():
    result = [{"id": k, "label": v["label"], "detail": v["detail"], "kind": v["kind"]}
              for k, v in TARGETS.items()]
    mobs = _discover_mobs()
    for name in sorted(mobs, key=lambda k: mobs[k]["label"].lower()):
        v = mobs[name]
        result.append({"id": name, "label": v["label"], "detail": v["detail"],
                       "kind": v["kind"]})
    return result


def backup_path_for(name):
    return os.path.join(_game_data_dir(), ".premodel-" + _backup_suffix(name))


def backup_exists(name):
    return os.path.isfile(backup_path_for(name))


def _report(progress, msg):
    if progress:
        progress(msg)


def _find_bundle(folder, progress):
    candidates = []
    for cur, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in files:
            p = os.path.join(cur, fn)
            low = fn.lower()
            if low.endswith(BUNDLE_EXTS):
                candidates.append((2, os.path.getsize(p), p))
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][2]

    # tenta qualquer arquivo UnityPy-carregavel que tenha uma Mesh
    UnityPy = _unitypy()
    for cur, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in files:
            p = os.path.join(cur, fn)
            if os.path.getsize(p) > 300 * 1024 * 1024:
                continue
            try:
                env = UnityPy.load(p)
            except Exception:
                continue
            if any(o.type.name == "Mesh" for o in env.objects):
                candidates.append((1, os.path.getsize(p), p))
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][2]
    return None


def _find_model_files(folder):
    models, textures = [], []
    for cur, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in files:
            p = os.path.join(cur, fn)
            low = fn.lower()
            if low.endswith(MODEL_EXTS):
                models.append(p)
            elif low.endswith(TEXTURE_EXTS):
                textures.append(p)
    return sorted(models), sorted(textures)


def _primary_model_and_textures(folder, models, textures, progress=None):
    """Escolhe um unico modelo para a aplicacao atual.

    Pastas de download costumam conter o GLB original, o OBJ convertido e
    varias variantes geradas em testes anteriores (reduzida, eve, welded...).
    Importar todos para o Unity gera um AssetBundle com varias meshes e estoura
    o espaco em /tmp. O arquivo mais recente é o que o usuario acabou de
    escolher/converter; as texturas ficam ao lado dele ou em `textures/`.
    """
    models = sorted(models)
    if len(models) <= 1:
        return models, textures
    primary = max(models, key=lambda p: (os.path.getmtime(p),
                                         os.path.getsize(p)))
    _report(progress, "modelo selecionado: %s" % os.path.basename(primary))
    base = os.path.dirname(primary)
    parent = os.path.dirname(base)
    allowed = {base, parent, os.path.join(parent, "textures")}
    chosen = [p for p in textures if os.path.dirname(p) in allowed]
    if not chosen:
        chosen = textures
    return [primary], chosen


def _pick_bundle_texture(textures, progress=None):
    """Manda uma unica textura de cor ao Unity (o resto so custa importacao)."""
    if len(textures) <= 1:
        return textures

    def score(path):
        name = _norm_name(os.path.basename(path))
        value = 0
        if any(x in name for x in ("color", "albedo", "diffuse",
                                   "basecolor", "base_color")):
            value += 60
        elif "mat0" in name or name.endswith("_col") or name.endswith("_col0"):
            value += 30
        elif "atlas" in name:
            value += 10
        if any(x in name for x in ("normal", "orm", "rough", "metal",
                                   "occlusion", "ao", "mask", "gloss",
                                   "bump", "specular", "channels", "emissive",
                                   "height", "displace")):
            value -= 100
        return value

    best = max(textures, key=score)
    _report(progress, "textura do bundle: %s" % os.path.basename(best))
    return [best]


def _find_unity_editor():
    explicit = os.environ.get("JADE_UNITY_EDITOR")
    if explicit and os.path.isfile(explicit):
        return explicit
    exe = "Unity.exe" if IS_WIN else "Unity"
    patterns = []
    if IS_WIN:
        for pf in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                   os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            patterns.append(os.path.join(pf, "Unity", "Hub", "Editor", "*", "Editor", exe))
            patterns.append(os.path.join(pf, "Unity", "Editor", "*", "Editor", exe))
    else:
        patterns.append(os.path.expanduser("~/Unity/Hub/Editor/*/Editor/Unity"))
        patterns.append("/opt/Unity/Hub/Editor/*/Editor/Unity")
    found = []
    for pat in patterns:
        found.extend(glob.glob(pat))
    if not found:
        return None

    def key(p):
        m = re.search(r"(\d+\.\d+\.\d+[a-z]*\d*)", p)
        return tuple(int(x) if x.isdigit() else x for x in re.findall(r"\d+|[a-z]+", m.group(1))) if m else (0,)

    found.sort(key=key)
    return found[-1]


UNITY_EDITOR_SCRIPT = r'''using UnityEditor;
using UnityEngine;
using System.IO;
using System.Linq;

public static class JadeModelToBundle {
    public static void Build() {
        string proj = Directory.GetParent(Application.dataPath).FullName;
        string[] paths = File.ReadAllLines(Path.Combine(Application.dataPath, "Editor/jade_paths.txt"));
        string input = paths[0].Trim();
        string outDir = paths[1].Trim();
        string name = paths[2].Trim();

        var rel = Directory.GetFiles(input, "*", SearchOption.AllDirectories)
            .Where(f => f.EndsWith(".fbx") || f.EndsWith(".obj") || f.EndsWith(".dae") ||
                        f.EndsWith(".png") || f.EndsWith(".jpg") || f.EndsWith(".jpeg") ||
                        f.EndsWith(".tga") || f.EndsWith(".psd"))
            .Select(f => "Assets/Source/" + Path.GetRelativePath(input, f).Replace('\\', '/'))
            .ToArray();

        foreach (var p in rel) {
            var imp = AssetImporter.GetAtPath(p);
            if (imp is ModelImporter mi) {
                mi.animationType = ModelImporterAnimationType.Generic;
                mi.meshCompression = ModelImporterMeshCompression.Off;
                mi.isReadable = true;
                mi.materialImportMode = ModelImporterMaterialImportMode.ImportStandard;
                mi.SaveAndReimport();
            }
        }

        Directory.CreateDirectory(outDir);
        var target = Application.platform == RuntimePlatform.LinuxEditor
            ? BuildTarget.StandaloneLinux64
            : BuildTarget.StandaloneWindows64;
        BuildPipeline.BuildAssetBundles(outDir,
            new[] { new AssetBundleBuild { assetBundleName = name, assetNames = rel } },
            BuildAssetBundleOptions.ChunkBasedCompression, target);
        if (File.Exists(Path.Combine(outDir, name)))
            Debug.Log("JADE_MODEL_BUNDLE_OK " + Path.Combine(outDir, name));
        else
            Debug.LogError("JADE_MODEL_BUNDLE_FAIL " + Path.Combine(outDir, name));
    }
}
'''


_GLB_JSON = 0x4E4F534A
_GLB_BIN = 0x004E4942
_COMPONENT_SIZE = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2),
                   5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
_ACCESSOR_NUM = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _safe_name(text, default="material"):
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", text or "").strip("_")
    return name or default


def _glb_chunks(raw):
    magic, version, total = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF" or version != 2:
        raise RuntimeError("GLB invalido (magic=%r versao=%s)" % (magic, version))
    chunks, pos = {}, 12
    while pos + 8 <= min(total, len(raw)):
        length, kind = struct.unpack_from("<II", raw, pos)
        pos += 8
        chunks[kind] = raw[pos:pos + length]
        pos += length
    if _GLB_JSON not in chunks:
        raise RuntimeError("GLB sem chunk JSON")
    return json.loads(chunks[_GLB_JSON].decode("utf-8", "replace")), chunks.get(_GLB_BIN, b"")


def _gltf_buffer(gltf, blob, folder, index=0):
    buffers = gltf.get("buffers") or []
    if index >= len(buffers):
        raise RuntimeError("buffer GLB %d ausente" % index)
    item = buffers[index]
    uri = item.get("uri")
    if not uri:
        return blob
    if uri.startswith("data:"):
        return base64.b64decode(uri.split(",", 1)[1])
    path = os.path.join(folder, uri)
    with open(path, "rb") as fh:
        return fh.read()


def _read_accessor(gltf, buf, index):
    """Devolve (valores achatados, quantidade de componentes) de um accessor."""
    acc = gltf["accessors"][index]
    code, size = _COMPONENT_SIZE[acc["componentType"]]
    count = int(acc["count"])
    num = _ACCESSOR_NUM.get(acc.get("type", "SCALAR"), 1)
    view = gltf["bufferViews"][acc["bufferView"]]
    start = int(view.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    stride = int(view.get("byteStride", size * num))
    scale = 1.0
    if acc.get("normalized") and acc["componentType"] in (5120, 5121, 5122, 5123):
        scale = {5120: 1.0 / 127, 5121: 1.0 / 255,
                 5122: 1.0 / 32767, 5123: 1.0 / 65535}[acc["componentType"]]
    flat = array.array(code)
    if stride == size * num:
        step = 65536
        for base in range(0, count, step):
            amount = min(step, count - base)
            flat.extend(struct.unpack_from("<%d%s" % (num * amount, code),
                                           buf, start + base * stride))
    else:
        for i in range(count):
            off = start + i * stride
            for j in range(num):
                flat.append(struct.unpack_from("<%s" % code, buf, off + j * size)[0])
    if scale != 1.0:
        flat = array.array(code, [min(1.0, max(-1.0, v * scale)) for v in flat])
    return flat, num


def _mat_identity():
    return [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]


def _mat_mul(a, b):
    """Multiplica matrizes 4x4 em ordem coluna-major (formato glTF)."""
    out = [0.0] * 16
    for col in range(4):
        for row in range(4):
            out[col * 4 + row] = sum(a[k * 4 + row] * b[col * 4 + k] for k in range(4))
    return out


def _node_matrix(node):
    if "matrix" in node:
        return list(node["matrix"])
    tx, ty, tz = node.get("translation", (0.0, 0.0, 0.0))
    sx, sy, sz = node.get("scale", (1.0, 1.0, 1.0))
    x, y, z, w = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    m = [1 - 2 * (y * y + z * z), 2 * (x * y + z * w), 2 * (x * z - y * w), 0.0,
         2 * (x * y - z * w), 1 - 2 * (x * x + z * z), 2 * (y * z + x * w), 0.0,
         2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y), 0.0,
         0.0, 0.0, 0.0, 1.0]
    for col, value in enumerate((sx, sy, sz)):
        for row in range(3):
            m[col * 4 + row] *= value
    m[12], m[13], m[14] = tx, ty, tz
    return m


def _node_world_matrices(gltf):
    nodes = gltf.get("nodes") or []
    world = {}

    def visit(index, parent):
        if index in world or index >= len(nodes):
            return
        m = _mat_mul(parent, _node_matrix(nodes[index]))
        world[index] = m
        for child in nodes[index].get("children", []) or []:
            visit(child, m)

    roots = []
    for scene in gltf.get("scenes", []) or []:
        roots.extend(scene.get("nodes", []) or [])
    for root in roots:
        visit(root, _mat_identity())
    for index in range(len(nodes)):
        visit(index, _mat_identity())
    return world


def _transform_point(m, values, translate=True):
    x, y, z = values[0], values[1], values[2]
    t = 1.0 if translate else 0.0
    return (m[0] * x + m[4] * y + m[8] * z + m[12] * t,
            m[1] * x + m[5] * y + m[9] * z + m[13] * t,
            m[2] * x + m[6] * y + m[10] * z + m[14] * t)


def _uri_bytes(uri, folder):
    if uri.startswith("data:"):
        return base64.b64decode(uri.split(",", 1)[1])
    with open(os.path.join(folder, uri), "rb") as fh:
        return fh.read()


def convert_glb_to_obj(path, progress=None):
    """Converte um GLB estatico em OBJ + MTL + PNG para o Unity importar."""
    folder = os.path.dirname(os.path.abspath(path))
    stem = _safe_name(os.path.splitext(os.path.basename(path))[0], "model")
    with open(path, "rb") as fh:
        gltf, blob = _glb_chunks(fh.read())
    buf = _gltf_buffer(gltf, blob, folder)

    # so a textura base (albedo) interessa: a ferramenta usa um unico atlas/material
    mat_textures = {}
    for index, mat in enumerate(gltf.get("materials") or []):
        tex_ref = ((mat.get("pbrMetallicRoughness") or {}).get("baseColorTexture") or {})
        if "index" not in tex_ref:
            continue
        tex = (gltf.get("textures") or [])[tex_ref["index"]]
        image = (gltf.get("images") or [])[tex["source"]]
        if "bufferView" in image:
            view = gltf["bufferViews"][image["bufferView"]]
            off = int(view.get("byteOffset", 0))
            data = buf[off:off + int(view["byteLength"])]
            mime = image.get("mimeType", "image/png")
        elif image.get("uri"):
            data = _uri_bytes(image["uri"], folder)
            mime = image.get("mimeType") or os.path.splitext(image["uri"])[1]
        else:
            continue
        ext = ".jpg" if "jpeg" in mime else ".png"
        name = "%s_mat%d%s" % (stem, index, ext)
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(data)
        mat_textures[index] = name

    mtl_path = os.path.join(folder, stem + ".mtl")
    obj_path = os.path.join(folder, stem + ".obj")
    used = set()
    for mesh in gltf.get("meshes") or []:
        for prim in mesh.get("primitives") or []:
            if prim.get("mode", 4) in (4, 5, 6):
                used.add(prim.get("material"))
    with open(mtl_path, "w", encoding="utf-8") as mtl:
        for index in sorted(used, key=lambda v: (v is None, v or 0)):
            name = _safe_name("mat%d" % index if index is None else
                              (gltf["materials"][index].get("name") or "mat%d" % index),
                              "mat%d" % index)
            mtl.write("newmtl %s\nKd 1 1 1\n" % name)
            if index is not None and index in mat_textures:
                mtl.write("map_Kd %s\n" % mat_textures[index])

    world = _node_world_matrices(gltf)
    offset = 0
    with open(obj_path, "w", encoding="utf-8") as obj:
        obj.write("mtllib %s\n" % os.path.basename(mtl_path))
        for node_id, node in enumerate(gltf.get("nodes") or []):
            if "mesh" not in node or node_id not in world:
                continue
            matrix = world[node_id]
            for prim in (gltf["meshes"][node["mesh"]].get("primitives") or []):
                mode = prim.get("mode", 4)
                if mode not in (4, 5, 6):
                    continue
                attrs = prim.get("attributes") or {}
                if "POSITION" not in attrs:
                    continue
                pos, _ = _read_accessor(gltf, buf, attrs["POSITION"])
                npos = len(pos) // 3
                if npos == 0:
                    continue
                uv = (_read_accessor(gltf, buf, attrs["TEXCOORD_0"])[0]
                      if "TEXCOORD_0" in attrs else None)
                nor = (_read_accessor(gltf, buf, attrs["NORMAL"])[0]
                       if "NORMAL" in attrs else None)
                indices = (_read_accessor(gltf, buf, prim["indices"])[0]
                           if "indices" in prim else array.array("I", range(npos)))

                material = prim.get("material")
                name = _safe_name("mat%d" % material if material is None else
                                  (gltf["materials"][material].get("name") or "mat%d" % material),
                                  "mat%d" % material)
                obj.write("o %s\nusemtl %s\n" % (_safe_name(node.get("name"), "mesh"), name))
                for i in range(npos):
                    point = _transform_point(matrix, (pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]))
                    obj.write("v %.7g %.7g %.7g\n" % point)
                    if uv and len(uv) >= (i + 1) * 2:
                        obj.write("vt %.7g %.7g\n" % (uv[i * 2], 1.0 - uv[i * 2 + 1]))
                    else:
                        obj.write("vt 0 0\n")
                    if nor and len(nor) >= (i + 1) * 3:
                        normal = _transform_point(matrix, (nor[i * 3], nor[i * 3 + 1], nor[i * 3 + 2]),
                                                  translate=False)
                        length = math.sqrt(sum(v * v for v in normal)) or 1.0
                        normal = tuple(v / length for v in normal)
                        obj.write("vn %.7g %.7g %.7g\n" % normal)
                    else:
                        obj.write("vn 0 0 1\n")

                def face(a, b, c):
                    obj.write("f %d/%d/%d %d/%d/%d %d/%d/%d\n" %
                              (offset + a + 1, offset + a + 1, offset + a + 1,
                               offset + b + 1, offset + b + 1, offset + b + 1,
                               offset + c + 1, offset + c + 1, offset + c + 1))

                if mode == 4:
                    for i in range(0, len(indices) - 2, 3):
                        face(indices[i], indices[i + 1], indices[i + 2])
                elif mode == 5:
                    for i in range(0, len(indices) - 2):
                        a, b, c = indices[i], indices[i + 1], indices[i + 2]
                        face(a, c, b) if i % 2 else face(a, b, c)
                else:
                    for i in range(1, len(indices) - 1):
                        face(indices[0], indices[i], indices[i + 1])
                offset += npos
    _report(progress, "GLB convertido: %s" % obj_path)
    return obj_path


# Perfil Eve: ~195 mil triangulos, um UV/normal por vertice.
_EVE_DEFAULT_TRIANGLES = 195000


def _triangles_to_clusters(target_triangles):
    """Fallback: converte triangulos em clusters quando o pyfqmr nao existe."""
    if not target_triangles or target_triangles <= 0:
        return 85000
    return max(2000, int(round(float(target_triangles) / 2.34)))


def _uv_for_new_vertices(verts, uv_one, new_verts):
    """Leva o UV medio de cada vertice original para os vertices reduzidos."""
    import numpy as np

    if not len(new_verts) or not len(verts):
        return np.zeros((len(new_verts), 2), dtype=np.float64)
    cell = max(float(np.max(verts.max(axis=0) - verts.min(axis=0))) / 1000.0, 1e-7)
    base = np.floor(verts.min(axis=0) / cell).astype(np.int64)
    buckets = {}
    for idx, key in enumerate(np.floor(verts / cell).astype(np.int64) - base):
        buckets.setdefault(tuple(int(x) for x in key), []).append(idx)
    result = np.zeros((len(new_verts), 2), dtype=np.float64)
    for j, point in enumerate(new_verts):
        kx, ky, kz = (int(x) for x in
                      (np.floor(point / cell).astype(np.int64) - base))
        best, best_dist = -1, None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for idx in buckets.get((kx + dx, ky + dy, kz + dz), ()):
                        dist = float(np.sum((verts[idx] - point) ** 2))
                        if best_dist is None or dist < best_dist:
                            best, best_dist = idx, dist
        if best >= 0:
            result[j] = uv_one[best]
    return result


def _pyfqmr_reduce(verts, faces_v, target_triangles, progress=None,
                   preserve_border=True):
    """Reducao por quadrics usando pyfqmr (GitHub Kramer84, licenca MIT)."""
    import numpy as np

    if target_triangles <= 0 or len(faces_v) <= target_triangles:
        return None
    try:
        import pyfqmr
        simplifier = pyfqmr.Simplify()
        simplifier.setMesh(np.ascontiguousarray(verts, dtype=np.float32),
                           np.ascontiguousarray(faces_v, dtype=np.int32))
        simplifier.simplify_mesh(target_count=int(target_triangles),
                                 aggressiveness=7,
                                 preserve_border=bool(preserve_border),
                                 verbose=False)
        new_verts, new_faces, _ = simplifier.getMesh()
        new_verts = np.asarray(new_verts, dtype=np.float64)
        new_faces = np.asarray(new_faces, dtype=np.int64).reshape(-1, 3)
        if not len(new_faces) or not len(new_verts):
            return None
        _report(progress, "pyfqmr: %d -> %d triangulos" %
                (len(faces_v), len(new_faces)))
        return new_verts, new_faces
    except Exception as exc:
        _report(progress, "pyfqmr indisponivel (%s); usando reamostragem interna" % exc)
        return None


def _normalize_obj_eve(src, dst, progress=None, target_triangles=0,
                       force=False):
    """Normaliza um OBJ para o perfil Eve com numero de triangulos controlado.

    Usa pyfqmr quando disponivel; sem ele, mantem a reamostragem por clusters.
    Um unico UV/normal por vertice evita a explosao de vertices por costuras.
    """
    import numpy as np

    vs, vts, fv, ft = [], [], [], []
    with open(src, "r", errors="replace") as fh:
        for line in fh:
            if line.startswith("v "):
                vs.append([float(x) for x in line.split()[1:4]])
            elif line.startswith("vt "):
                vts.append([float(x) for x in line.split()[1:3]])
            elif line.startswith("f "):
                iv, it = [], []
                for tok in line.split()[1:]:
                    parts = tok.split("/")
                    iv.append(int(parts[0]) - 1)
                    it.append(int(parts[1]) - 1 if len(parts) > 1 and parts[1] else -1)
                if len(iv) == 3:
                    fv.append(iv)
                    ft.append(it)
    target = int(target_triangles or 0) or _EVE_DEFAULT_TRIANGLES
    limit = target if target_triangles else 250000
    if len(fv) <= limit and not force:
        shutil.copy2(src, dst)
        return dst
    if not fv:
        shutil.copy2(src, dst)
        return dst

    verts = np.asarray(vs, dtype=np.float64)
    tex = np.asarray(vts, dtype=np.float64) if vts else np.zeros((1, 2))
    faces_v = np.asarray(fv, dtype=np.int64)
    faces_t = np.asarray(ft, dtype=np.int64)

    uv_sum = np.zeros((len(verts), 2), dtype=np.float64)
    uv_cnt = np.zeros(len(verts), dtype=np.int64)
    valid = faces_t >= 0
    if valid.any() and len(tex):
        np.add.at(uv_sum, faces_v[valid], tex[np.clip(faces_t[valid], 0, len(tex) - 1)])
        np.add.at(uv_cnt, faces_v[valid], 1)
    uv_cnt[uv_cnt == 0] = 1
    uv_one = uv_sum / uv_cnt[:, None]

    # Com alvo explicito, preservar bordas impede o pyfqmr de chegar ao numero
    # pedido (ex.: 45000 pedidos viravam 50524); no perfil padrao preservamos.
    reduced = _pyfqmr_reduce(verts, faces_v, target, progress,
                             preserve_border=not bool(target_triangles))
    if reduced is not None:
        pos, remap = reduced
        uv = _uv_for_new_vertices(verts, uv_one, pos)
    else:
        clusters = _triangles_to_clusters(target)
        extent = verts.max(axis=0) - verts.min(axis=0)
        extent[extent == 0] = 1.0
        lo, hi, inverse = 20, 1500, None
        for _ in range(14):
            grid = (lo + hi) // 2
            cells = np.floor((verts - verts.min(axis=0)) / extent * grid).astype(np.int64)
            _, inv = np.unique(cells, axis=0, return_inverse=True)
            inverse = inv
            if int(inv.max()) + 1 < clusters:
                lo = grid
            else:
                hi = grid
        count = int(inverse.max()) + 1
        weights = np.bincount(inverse).astype(np.float64)
        pos = np.zeros((count, 3), dtype=np.float64)
        uv = np.zeros((count, 2), dtype=np.float64)
        np.add.at(pos, inverse, verts)
        np.add.at(uv, inverse, uv_one)
        pos /= weights[:, None]
        uv /= weights[:, None]
        remap = inverse[faces_v]
        keep = ((remap[:, 0] != remap[:, 1]) & (remap[:, 1] != remap[:, 2]) &
                (remap[:, 2] != remap[:, 0]))
        remap = remap[keep]
        _report(progress, "reamostragem interna: %d clusters, %d triangulos" %
                (count, len(remap)))

    normals = np.zeros_like(pos)
    a, b, c = pos[remap[:, 0]], pos[remap[:, 1]], pos[remap[:, 2]]
    fn = np.cross(b - a, c - a)
    np.add.at(normals, remap[:, 0], fn)
    np.add.at(normals, remap[:, 1], fn)
    np.add.at(normals, remap[:, 2], fn)
    length = np.linalg.norm(normals, axis=1)
    length[length == 0] = 1.0
    normals /= length[:, None]

    name = _safe_name(os.path.splitext(os.path.basename(dst))[0], "mesh")
    with open(dst, "w") as fh:
        fh.write("o %s\n" % name)
        for point in pos:
            fh.write("v %.7g %.7g %.7g\n" % tuple(point))
        for point in uv:
            fh.write("vt %.7g %.7g\n" % tuple(point))
        for point in normals:
            fh.write("vn %.7g %.7g %.7g\n" % tuple(point))
        for i, j, k in remap:
            fh.write("f %d/%d/%d %d/%d/%d %d/%d/%d\n" %
                     (i + 1, i + 1, i + 1, j + 1, j + 1, j + 1, k + 1, k + 1, k + 1))
    _report(progress, "perfil Eve aplicado: %d vertices, %d triangulos" %
            (len(pos), len(remap)))
    return dst


def _normalize_folder_for_bundle(folder, models, textures, progress=None,
                                 target_triangles=0):
    """Deixa os OBJ estaticos no mesmo padrao da malha do player (Eve)."""
    out = tempfile.mkdtemp(prefix="jade-model-eve-")
    force = bool(target_triangles and target_triangles > 0)
    new_models = []
    for path in models:
        dst = os.path.join(out, os.path.basename(path))
        if path.lower().endswith(".obj"):
            _normalize_obj_eve(path, dst, progress, target_triangles, force)
        else:
            shutil.copy2(path, dst)
        new_models.append(dst)
    new_textures = []
    for path in textures:
        dst = os.path.join(out, os.path.basename(path))
        shutil.copy2(path, dst)
        new_textures.append(dst)
    return out, new_models, new_textures


def convert_fbx_to_bundle(folder, progress=None, target_triangles=0, selected=None):
    """Converte UM FBX/OBJ/DAE/GLB para AssetBundle usando o Unity Editor."""
    unity = _find_unity_editor()
    if not unity:
        raise RuntimeError("Unity Editor nao encontrado. Defina JADE_UNITY_EDITOR.")

    save_folder = folder
    models, textures = selected if selected else _find_model_files(folder)
    converted = []
    for path in [p for p in models if p.lower().endswith(".glb")]:
        _report(progress, "convertendo GLB: %s" % os.path.basename(path))
        convert_glb_to_obj(path, progress)
        stem = _safe_name(os.path.splitext(os.path.basename(path))[0], "model")
        converted.append((path, os.path.join(os.path.dirname(path), stem + ".obj")))
    if converted:
        mapping = dict(converted)
        models = [mapping.get(p, p) for p in models]
        glb_dir = os.path.dirname(converted[0][1])
        stem = _safe_name(os.path.splitext(os.path.basename(converted[0][0]))[0],
                          "model")
        extra = [p for p in _find_model_files(glb_dir)[1]
                 if os.path.basename(p).startswith(stem + "_mat")]
        textures = list(dict.fromkeys(textures + extra))
    models = [p for p in models if not p.lower().endswith(".glb") and os.path.isfile(p)]
    textures = _pick_bundle_texture([p for p in textures if os.path.isfile(p)],
                                    progress)
    if not models:
        raise RuntimeError("nenhum FBX/OBJ/DAE encontrado na pasta: %s" % folder)

    eve_tmp = None
    if any(p.lower().endswith(".obj") for p in models):
        folder, models, textures = _normalize_folder_for_bundle(
            folder, models, textures, progress, target_triangles)
        eve_tmp = folder

    free = shutil.disk_usage(tempfile.gettempdir()).free
    if free < 512 * 1024 * 1024:
        raise RuntimeError("espaco insuficiente em %s (%d MB livres); "
                           "limpe /tmp antes de converter" %
                           (tempfile.gettempdir(), free // (1024 * 1024)))

    proj = tempfile.mkdtemp(prefix="jade-model-unity-")
    try:
        src = os.path.join(proj, "Assets", "Source")
        edir = os.path.join(proj, "Assets", "Editor")
        out_dir = os.path.join(proj, "Bundle")
        os.makedirs(src, exist_ok=True)
        os.makedirs(edir, exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)

        for p in models + textures:
            rel = os.path.relpath(p, folder)
            dst = os.path.join(src, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(p, dst)

        with open(os.path.join(edir, "JadeModelToBundle.cs"), "w", encoding="utf-8") as fh:
            fh.write(UNITY_EDITOR_SCRIPT)
        with open(os.path.join(edir, "jade_paths.txt"), "w", encoding="utf-8") as fh:
            fh.write(src + "\n" + out_dir + "\nmodel\n")

        log = os.path.join(proj, "unity.log")
        cmd = [unity, "-quit", "-batchmode", "-nographics", "-accept-apiupdate",
               "-projectPath", proj, "-executeMethod", "JadeModelToBundle.Build",
               "-logFile", log]
        _report(progress, "convertendo modelo com Unity (pode demorar)...")
        try:
            rc = subprocess.call(cmd, cwd=proj, timeout=900)
        except subprocess.TimeoutExpired:
            raise RuntimeError("Unity demorou demais na conversao (900s)")
        bundle = os.path.join(out_dir, "model")
        if rc != 0 or not os.path.isfile(bundle):
            lines = []
            try:
                with open(log, "r", errors="replace") as fh:
                    lines = fh.readlines()
            except OSError:
                pass
            keys = [ln.strip() for ln in lines
                    if any(word in ln for word in
                           ("Failed to write", "JADE_MODEL_BUNDLE_FAIL",
                            "error CS", "Exception", "No space",
                            "out of memory"))]
            detail = "\n".join(keys[-12:]) if keys else "".join(lines[-25:])
            raise RuntimeError("falha ao converter com Unity (rc=%s)\n%s" %
                               (rc, detail))

        # guarda o bundle convertido junto da pasta para reutilizacao
        keep = os.path.join(save_folder, "jade-model-bundle")
        os.makedirs(keep, exist_ok=True)
        dst = os.path.join(keep, "model.bundle")
        shutil.copy2(bundle, dst)
        try:
            with open(dst + ".jade-triangles", "w", encoding="utf-8") as fh:
                fh.write(str(int(target_triangles or 0)))
        except OSError:
            pass
        _report(progress, "bundle convertido: %s (alvo de triangulos=%s)" %
                (dst, int(target_triangles or 0)))
        return dst
    finally:
        shutil.rmtree(proj, ignore_errors=True)
        if eve_tmp:
            shutil.rmtree(eve_tmp, ignore_errors=True)


def prepare_model_folder(folder, progress=None, target_triangles=0):
    """Garante que a pasta tenha um AssetBundle e devolve o caminho dele."""
    folder = os.path.abspath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        raise RuntimeError("pasta nao encontrada: %s" % folder)

    bundle = _find_bundle(folder, progress)
    models, textures = _find_model_files(folder)
    if bundle:
        # Se o usuario trocou o GLB/OBJ/textura depois da conversao anterior,
        # reaproveitar o bundle antigo faria o mob continuar com o modelo velho.
        sources = [p for p in models + textures if os.path.isfile(p)]
        stale = bool(sources) and max(os.path.getmtime(p) for p in sources) > \
            os.path.getmtime(bundle)
        reason = "modelo mais novo que o bundle"
        if not stale:
            try:
                with open(bundle + ".jade-triangles", "r", encoding="utf-8") as fh:
                    old = int(fh.read().strip() or 0)
            except (OSError, ValueError):
                old = -1
            if old != int(target_triangles or 0):
                stale = True
                if old < 0:
                    reason = "bundle sem registro de poligonos"
                elif target_triangles:
                    reason = "alvo de poligonos mudou (%d -> %d)" % (
                        old, int(target_triangles))
                else:
                    reason = "alvo de poligonos voltou ao padrao (%d -> 0)" % old
        if stale:
            _report(progress, "%s; reconvertendo..." % reason)
            try:
                os.remove(bundle)
            except OSError:
                pass
        else:
            _report(progress, "bundle encontrado: %s" % bundle)
            return bundle

    if not models:
        raise RuntimeError("a pasta nao tem AssetBundle nem GLB/FBX/OBJ/DAE")
    models, textures = _primary_model_and_textures(folder, models, textures,
                                                   progress)
    _report(progress, "convertendo %d modelo(s) para AssetBundle..." % len(models))
    return convert_fbx_to_bundle(folder, progress, target_triangles,
                                 selected=(models, textures))


def _mesh_info(obj, kind):
    try:
        m = obj.read()
    except Exception:
        return {"obj": obj, "score": -1, "verts": 0, "subs": 0, "bones": 0,
                "name": ""}
    verts = int(getattr(m.m_VertexData, "m_VertexCount", 0) or 0)
    subs = len(getattr(m, "m_SubMeshes", []) or [])
    bones = 0
    for bp in getattr(m, "m_BindPose", []) or []:
        rows = getattr(bp, "rows", None)
        if rows:
            bones += len(rows)
        elif any(hasattr(bp, name) for name in ("e00", "m00")):
            # UnityPy pode devolver Matrix4x4f (e00..e33) em vez de Matrix4x4
            bones += 1
    score = verts + subs * 10
    if kind == "skinned":
        score += bones * 1000
    return {"obj": obj, "score": score, "verts": verts, "subs": subs,
            "bones": bones, "name": getattr(m, "m_Name", "")}


def _pick_mesh(env, kind):
    meshes = [o for o in env.objects if o.type.name == "Mesh"]
    if not meshes:
        raise RuntimeError("o bundle nao contem nenhuma Mesh")
    infos = [_mesh_info(o, kind) for o in meshes]
    infos.sort(key=lambda x: x["score"], reverse=True)
    return infos[0]


def _norm_name(text):
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")


def _source_model_hint(folder, env, mesh_obj):
    """Nome do modelo de origem que provavelmente gerou a malha escolhida.

    Bundles feitos a partir de uma pasta com varios modelos tem varias meshes e
    varias texturas parecidas. A ordem das meshes por vertice acompanha a ordem
    dos arquivos de origem por vertice; isso permite casar a mesh com a textura
    certa em vez de escolher qualquer `*_mat0`.
    """
    models, _ = _find_model_files(folder)
    models = [p for p in models if not p.lower().endswith(".glb")]
    if not models:
        return ""
    if len(models) == 1:
        return _norm_name(os.path.splitext(os.path.basename(models[0]))[0])

    def source_vertices(path):
        if not path.lower().endswith(".obj"):
            return os.path.getsize(path)
        count = 0
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if line.startswith("v "):
                        count += 1
        except OSError:
            pass
        return count

    meshes = [o for o in env.objects if o.type.name == "Mesh"]

    def mesh_vertices(obj):
        try:
            return int(getattr(obj.read().m_VertexData, "m_VertexCount", 0) or 0)
        except Exception:
            return 0

    meshes.sort(key=mesh_vertices)
    models.sort(key=source_vertices)
    try:
        index = meshes.index(mesh_obj)
    except ValueError:
        return ""
    if index >= len(models):
        return ""
    return _norm_name(os.path.splitext(os.path.basename(models[index]))[0])


def _pick_texture_detailed(env, folder, mesh_obj=None, progress=None):
    """Escolhe a textura de cor e devolve (objeto, descricao da escolha)."""
    from PIL import Image, ImageStat

    texs = [o for o in env.objects if o.type.name == "Texture2D"]
    texs = [o for o in texs if o.path_id not in PROTECTED_TEXTURES]

    referenced = set()
    for obj in env.objects:
        if obj.type.name != "Material":
            continue
        try:
            mat = obj.read()
            for key, prop in mat.m_SavedProperties.m_TexEnvs:
                if key in ("_BaseMap", "_MainTex"):
                    pid = getattr(prop.m_Texture, "m_PathID", 0)
                    if pid:
                        referenced.add(pid)
        except Exception:
            pass

    hint = _source_model_hint(folder, env, mesh_obj) if mesh_obj else ""
    candidates = []
    for obj in texs:
        try:
            tex = obj.read()
        except Exception:
            continue
        name = getattr(tex, "m_Name", "") or ""
        n = _norm_name(name)
        value = int(tex.m_Width or 0) * int(tex.m_Height or 0)
        reasons = []

        if obj.path_id in referenced:
            value += 200_000_000
            reasons.append("material")
        if any(x in n for x in ("color", "albedo", "diffuse", "basecolor",
                                "base_color")):
            value += 60_000_000
            reasons.append("cor")
        elif "mat0" in n or n.endswith("_col") or n.endswith("_col0"):
            value += 30_000_000
            reasons.append("mat0")
        elif "atlas" in n:
            value += 10_000_000
            reasons.append("atlas")

        if any(x in n for x in ("normal", "orm", "rough", "metal", "occlusion",
                                "ao", "mask", "gloss", "bump", "specular",
                                "channels", "emissive", "height", "displace")):
            value -= 100_000_000
            reasons.append("auxiliar")
        if hint and (hint in n or n in hint):
            value += 20_000_000
            reasons.append("origem")

        # Content fallback: normal maps are blue-dominant; ORM/masks are gray.
        try:
            small = _decode_texture(tex).convert("RGB")
            small.thumbnail((96, 96))
            stat = ImageStat.Stat(small)
            r, g, b = stat.mean
            dev = max(stat.stddev)
            if b > r + 30 and b > g + 20 and b > 125:
                value -= 40_000_000
                reasons.append("azul-normal")
            elif dev < 11 and abs(r - g) < 13 and abs(g - b) < 13:
                value -= 20_000_000
                reasons.append("cinza")
        except Exception:
            pass

        candidates.append((value, obj, name, reasons))

    if not candidates:
        return _pick_texture_fallback(folder)

    candidates.sort(key=lambda item: item[0], reverse=True)
    best = candidates[0]
    info = {"name": best[2], "score": best[0], "reasons": best[3],
            "hint": hint,
            "candidates": [(n, v, r) for v, _, n, r in candidates[:8]]}
    for value, _, name, reasons in candidates[:6]:
        _report(progress, "textura candidata: %s | pontos=%d | %s" %
                (name, value, ",".join(reasons) or "generica"))
    return best[1], info


def _pick_texture_fallback(folder):
    """Ultimo recurso: maior PNG/JPG da pasta."""
    _, textures = _find_model_files(folder)
    if not textures:
        return None, {"name": "", "score": 0, "reasons": ["nenhuma"],
                      "candidates": []}
    try:
        from PIL import Image

        def area(path):
            try:
                with Image.open(path) as im:
                    return im.width * im.height
            except Exception:
                return os.path.getsize(path)

        textures.sort(key=area, reverse=True)
        return textures[0], {"name": os.path.basename(textures[0]),
                             "score": 0, "reasons": ["arquivo da pasta"],
                             "candidates": []}
    except Exception:
        return None, {"name": "", "score": 0, "reasons": ["nenhuma"],
                      "candidates": []}


def _pick_texture(env, folder):
    return _pick_texture_detailed(env, folder)[0]

    # fallback: maior PNG/JPG da pasta
    _, textures = _find_model_files(folder)
    if not textures:
        return None
    try:
        from PIL import Image
    except Exception:
        return None

    def fscore(p):
        try:
            with Image.open(p) as im:
                return im.width * im.height
        except Exception:
            return os.path.getsize(p)

    textures.sort(key=fscore, reverse=True)
    return textures[0]


def _next_id(assets):
    used = set(assets.objects.keys())
    positive = [x for x in used if x > 0]
    i = (max(positive) + 1) if positive else 100000
    while i in used:
        i += 1
    return i


def _clone_reader(assets, template, path_id, data=None):
    """Clona um ObjectReader. Para dados brutos (Mesh), use data=bytes."""
    nr = copy.copy(template)
    nr.path_id = path_id
    if data is None:
        data = template.get_raw_data()
    nr.data = data
    nr.byte_start = template.byte_start
    nr.byte_size = len(data)
    assets.objects[path_id] = nr
    assets.mark_changed()
    return nr


def _clone_parsed(assets, template, path_id):
    """Clona um objeto já parseado para edição (Texture2D/Material)."""
    parsed = template.read()
    nr = copy.copy(template)
    nr.path_id = path_id
    nr.data = None
    nr.byte_start = template.byte_start
    nr.byte_size = template.byte_size
    assets.objects[path_id] = nr
    assets.mark_changed()
    nr.save_typetree(parsed)
    return nr, parsed


def _decode_texture(tex):
    """Decodifica formatos comuns sem importar UnityPy.export (evita fmod)."""
    from PIL import Image
    data = bytes(tex.get_image_data())
    w, h = int(tex.m_Width or 0), int(tex.m_Height or 0)
    if not w or not h or not data:
        raise RuntimeError("textura do bundle esta vazia")
    fmt = int(tex.m_TextureFormat)

    if fmt in (10, 28):          # DXT1 / DXT1 Crunched
        mode, codec, arg, block = "RGBA", "bcn", 1, 8
    elif fmt == 11:              # DXT3
        mode, codec, arg, block = "RGBA", "bcn", 2, 16
    elif fmt in (12, 29):        # DXT5 / DXT5 Crunched
        mode, codec, arg, block = "RGBA", "bcn", 3, 16
    else:
        mode = codec = arg = block = None

    if block:
        bw, bh = ((w + 3) // 4) * 4, ((h + 3) // 4) * 4
        need = (bw // 4) * (bh // 4) * block
        if len(data) < need:
            raise RuntimeError("dados DXT incompletos (%d < %d)" % (len(data), need))
        img = Image.frombytes(mode, (bw, bh), data[:need], codec, arg)
        if (bw, bh) != (w, h):
            img = img.crop((0, 0, w, h))
    elif fmt == 4:               # RGBA32
        img = Image.frombytes("RGBA", (w, h), data, "raw", "RGBA")
    elif fmt == 3:               # RGB24
        img = Image.frombytes("RGB", (w, h), data, "raw", "RGB")
    elif fmt == 8:               # BGR24
        img = Image.frombytes("RGB", (w, h), data, "raw", "BGR")
    elif fmt == 14:              # BGRA32
        img = Image.frombytes("RGBA", (w, h), data, "raw", "BGRA")
    elif fmt == 5:               # ARGB32
        img = Image.frombytes("RGBA", (w, h), data, "raw", "ARGB")
    elif fmt == 1:               # Alpha8
        img = Image.frombytes("RGBA", (w, h), data, "raw", "A")
    else:
        raise RuntimeError("formato de textura %d nao suportado; exporte a textura como PNG" % fmt)

    return img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)


def _write_texture_rgba(tex, img):
    """Equivale a set_image(..., RGBA32, mipmap_count=1), sem UnityPy.export."""
    from PIL import Image
    img = img.convert("RGBA").transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    data = img.tobytes("raw", "RGBA")
    tex.m_Width = img.width
    tex.m_Height = img.height
    tex.image_data = data
    tex.m_CompleteImageSize = len(data)
    tex.m_TextureFormat = 4
    if hasattr(tex, "m_MipMap"):
        tex.m_MipMap = False
    if hasattr(tex, "m_MipCount"):
        tex.m_MipCount = 1
    stream = getattr(tex, "m_StreamData", None)
    if stream is not None:
        stream.path = ""
        stream.offset = 0
        stream.size = 0


def _make_texture(assets, template, path_id, source):
    """source = Texture2D (UnityPy) ou caminho de imagem."""
    from PIL import Image
    nr, tex = _clone_parsed(assets, template, path_id)
    if isinstance(source, str):
        img = Image.open(source).convert("RGBA")
    else:
        if hasattr(source, "read"):
            source = source.read()
        img = _decode_texture(source).convert("RGBA")
    tex.m_Name = "JadeModelTexture"
    _write_texture_rgba(tex, img)
    if hasattr(tex, "m_ColorSpace"):
        tex.m_ColorSpace = 1
    nr.save_typetree(tex)
    return path_id


def _make_material(assets, template, path_id, texture_id, name):
    nr, mat = _clone_parsed(assets, template, path_id)
    mat.m_Name = name
    PPtr = _pptr_cls()
    p = PPtr(m_FileID=0, m_PathID=texture_id, assetsfile=assets)
    for key, prop in mat.m_SavedProperties.m_TexEnvs:
        if key in ("_BaseMap", "_MainTex"):
            prop.m_Texture = p
    for key, col in mat.m_SavedProperties.m_Colors:
        if key in ("_BaseColor", "_Color"):
            col.r = col.g = col.b = col.a = 1.0
    if hasattr(mat, "m_ShaderKeywords"):
        mat.m_ShaderKeywords = ""
    nr.save_typetree(mat)
    return path_id


def _pptr_dict(pptr):
    """PPtr do UnityPy -> dicionario serializavel pelo typetree."""
    if isinstance(pptr, dict):
        return pptr
    return {"m_FileID": int(getattr(pptr, "m_FileID", 0) or 0),
            "m_PathID": int(getattr(pptr, "m_PathID", 0) or 0)}


def _set_obj_pptr(obj_reader, attr, pptr):
    # save_typetree e necessario: save() do SkinnedMeshRenderer nao persiste m_Mesh.
    tree = obj_reader.read_typetree()
    tree[attr] = _pptr_dict(pptr)
    obj_reader.save_typetree(tree)


def _set_material_pptr(obj_reader, pptr, index=0, mesh=None):
    tree = obj_reader.read_typetree()
    mats = list(tree.get("m_Materials") or [])
    value = _pptr_dict(pptr)
    if index < len(mats):
        mats[index] = value
    else:
        mats.append(value)
    tree["m_Materials"] = mats
    if mesh is not None:
        # SkinnedMeshRenderer: mesh e material precisam ser gravados juntos,
        # senao o segundo save restaura o m_Mesh antigo do cache.
        tree["m_Mesh"] = _pptr_dict(mesh)
    obj_reader.save_typetree(tree)


def _close_env_streams(env):
    """Fecha os handle de leitura: no Windows um arquivo aberto nao pode ser substituido."""
    for item in getattr(env, "files", {}).values():
        reader = getattr(item, "reader", None)
        stream = getattr(reader, "stream", None)
        close = getattr(stream, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


def _save_assets(assets, path, env=None):
    data = assets.save()
    if env is not None:
        _close_env_streams(env)
    tmp = path + ".jade-tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def _backup_files(paths, target):
    suffix = _backup_suffix(target)
    for p in paths:
        b = p + ".premodel-" + suffix
        if not os.path.isfile(b):
            shutil.copy2(p, b)


def _aabb_parts(aabb):
    if not aabb:
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    center = (float(getattr(aabb.m_Center, "x", 0) or 0),
              float(getattr(aabb.m_Center, "y", 0) or 0),
              float(getattr(aabb.m_Center, "z", 0) or 0))
    extent = (float(getattr(aabb.m_Extent, "x", 0) or 0),
              float(getattr(aabb.m_Extent, "y", 0) or 0),
              float(getattr(aabb.m_Extent, "z", 0) or 0))
    return center, extent


# VertexFormat usado a partir do Unity 2019 (o alvo e 6000.3f1).
_CHANNEL_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1,
                 8: 2, 9: 2, 10: 4, 11: 4}


def _mesh_version(mesh):
    reader = getattr(mesh, "object_reader", None)
    version = getattr(reader, "version", None) if reader is not None else None
    return tuple(int(x) for x in (version or (5, 0)))


def _vertex_stream_info(mesh):
    """Devolve (channels, [(offset, stride)]) como o UnityPy interpretava os dados.

    Unity 5+ nao grava ``m_Streams`` (ele e derivado dos canais). Usar um campo
    antigo/ausente fazia o ajuste de escala mexer em bytes de normais/tangentes.
    """
    vd = mesh.m_VertexData
    if not vd or not getattr(vd, "m_Channels", None):
        return None, None
    channels = list(vd.m_Channels)
    streams = getattr(vd, "m_Streams", None)
    if _mesh_version(mesh)[0] < 5 and streams:
        return channels, [(int(s.offset), int(s.stride)) for s in streams]
    count = 1 + max(int(c.stream) for c in channels)
    result = []
    offset = 0
    for index in range(count):
        stride = sum((int(c.dimension) & 0xF) * _CHANNEL_SIZE.get(int(c.format), 4)
                     for c in channels if int(c.stream) == index)
        result.append((offset, stride))
        offset = (offset + int(vd.m_VertexCount) * stride + 15) & ~15
    return channels, result


def _mesh_handler(mesh):
    """Le posicoes/UVs/pesos reais (o parsed nao traz os canais prontos)."""
    from UnityPy.helpers.MeshHelper import MeshHandler
    handler = MeshHandler(mesh)
    handler.process()
    return handler


def _mesh_vertices(mesh):
    import numpy as np
    try:
        verts = np.asarray(_mesh_handler(mesh).m_Vertices or [], dtype=np.float64)
    except Exception:
        verts = np.zeros((0, 3), dtype=np.float64)
    return verts.reshape((-1, 3))


def _mesh_vertex_bounds(mesh):
    verts = _mesh_vertices(mesh)
    if not len(verts):
        return None, None
    return verts.min(axis=0), verts.max(axis=0)


def _mesh_skin(mesh):
    import numpy as np
    try:
        handler = _mesh_handler(mesh)
        indices = np.asarray(getattr(handler, "m_BoneIndices", None) or [],
                             dtype=np.int64).reshape((-1, 4))
        weights = np.asarray(getattr(handler, "m_BoneWeights", None) or [],
                             dtype=np.float64).reshape((-1, 4))
    except Exception:
        indices = np.zeros((0, 4), dtype=np.int64)
        weights = np.zeros((0, 4), dtype=np.float64)
    return indices, weights


def _matrix_signature(matrices):
    keys = ("e00", "e01", "e02", "e03", "e10", "e11", "e12", "e13",
            "e20", "e21", "e22", "e23", "e30", "e31", "e32", "e33")
    values = []
    for matrix in (matrices or []):
        values.extend(float(getattr(matrix, key, 0) or 0) for key in keys)
    if not values:
        return ""
    return hashlib.sha256(struct.pack("<%df" % len(values), *values)).hexdigest()


def _safe_len(values):
    """len() sem usar truthiness (arrays numpy nao podem ser avaliados como bool)."""
    return int(len(values)) if values is not None else 0


def _ints_signature(values):
    if not values:
        return ""
    return hashlib.sha256(struct.pack("<%dq" % len(values),
                                      *[int(v) for v in values])).hexdigest()


def _aabbs_signature(values):
    nums = []
    for aabb in (values or []):
        for vec in (getattr(aabb, "m_Min", None), getattr(aabb, "m_Max", None)):
            nums.extend(float(getattr(vec, a, 0) or 0) for a in ("x", "y", "z"))
    if not nums:
        return ""
    return hashlib.sha256(struct.pack("<%df" % len(nums), *nums)).hexdigest()


def _texture_signature_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _texture_source_signature(source):
    """Assinatura da imagem final, aceitando arquivo, Texture2D ou leitor."""
    try:
        from PIL import Image
        if isinstance(source, str):
            with Image.open(source) as img:
                return _texture_signature_bytes(img.convert("RGBA").tobytes())
        if hasattr(source, "read"):
            source = source.read()
        if isinstance(source, Image.Image):
            img = source
        else:
            img = _decode_texture(source)
        return _texture_signature_bytes(img.convert("RGBA").tobytes())
    except Exception:
        return ""


def _texture_object_signature(obj):
    return _texture_source_signature(obj)


def _texture_sig_path(assets_path, target_name):
    return assets_path + ".jade-texture-" + _backup_suffix(target_name)


def _write_texture_signature(assets_path, target_name, signature):
    path = _texture_sig_path(assets_path, target_name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(signature or "")


def _read_texture_signature(assets_path, target_name):
    path = _texture_sig_path(assets_path, target_name)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except Exception:
        return ""


def _nearest_vertices(source, reference, cell=None):
    """Vizinho mais proximo por grade espacial, vetorizado com numpy."""
    import itertools
    import numpy as np

    source = np.asarray(source, dtype=np.float64).reshape((-1, 3))
    reference = np.asarray(reference, dtype=np.float64).reshape((-1, 3))
    nearest = np.zeros(len(source), dtype=np.int64)
    if not len(reference):
        return nearest
    try:
        from scipy.spatial import cKDTree
        _, idx = cKDTree(reference).query(source, k=1, workers=-1)
        return np.asarray(idx, dtype=np.int64)
    except Exception:
        pass
    span = reference.max(axis=0) - reference.min(axis=0)
    if cell is None or cell <= 0:
        cell = max(float(span.max()) / 48.0, 1e-9)

    ref_cells = np.floor(reference / cell).astype(np.int64)
    grid = {}
    for index, key in enumerate(ref_cells):
        grid.setdefault(tuple(int(x) for x in key), []).append(index)
    grid = {key: np.asarray(value, dtype=np.int64)
            for key, value in grid.items()}

    src_cells = np.floor(source / cell).astype(np.int64)
    uniq, inverse = np.unique(src_cells, axis=0, return_inverse=True)
    order = np.argsort(inverse, kind="stable")
    counts = np.bincount(inverse, minlength=len(uniq))
    starts = np.concatenate(([0], np.cumsum(counts)[:-1]))
    groups = [order[start:start + count]
              for start, count in zip(starts, counts)]

    offsets = tuple(itertools.product((-1, 0, 1), repeat=3))
    for cell_index, key_array in enumerate(uniq):
        key = tuple(int(x) for x in key_array)
        members = groups[cell_index]
        buckets = []
        for dx, dy, dz in offsets:
            neighbor = (key[0] + dx, key[1] + dy, key[2] + dz)
            if neighbor in grid:
                buckets.append(grid[neighbor])
        if buckets:
            candidates = np.unique(np.concatenate(buckets))
            pts = reference[candidates]
            diff = source[members][:, None, :] - pts[None, :, :]
            dist = np.einsum("ijk,ijk->ij", diff, diff)
            nearest[members] = candidates[np.argmin(dist, axis=1)]
            continue
        # celula sem vizinhos: varredura global em blocos
        best = np.full(len(members), np.inf)
        for start in range(0, len(reference), 20000):
            pts = reference[start:start + 20000]
            diff = source[members][:, None, :] - pts[None, :, :]
            dist = np.einsum("ijk,ijk->ij", diff, diff)
            local = np.argmin(dist, axis=1)
            values = dist[np.arange(len(members)), local]
            take = values < best
            best[take] = values[take]
            nearest[members[take]] = start + local[take]
    return nearest


def _append_skin_channels(mesh, indices, weights, progress=None):
    """Grava BlendWeight/BlendIndices (canais 12/13) na malha importada."""
    import numpy as np
    from UnityPy.classes import ChannelInfo
    vd = mesh.m_VertexData
    channels, streams = _vertex_stream_info(mesh)
    if not channels:
        raise RuntimeError("malha sem canais de vertice para receber ossos")
    count = int(vd.m_VertexCount)
    indices = np.asarray(indices, dtype=np.uint32).reshape((-1, 4))
    weights = np.asarray(weights, dtype=np.float32).reshape((-1, 4))
    if len(indices) != count or len(weights) != count:
        raise RuntimeError("quantidade de pesos de ossos diferente dos vertices")

    # Os canais sao indexados pela posicao na lista: remover os placeholders
    # (dimensao 0) mudaria o canal de UV de 4 para 3 e quebraria a textura.
    kept = list(channels[:12])
    stream_index = len(streams)
    offset = (streams[-1][0] + streams[-1][1] * count) if streams else 0
    offset = (offset + 15) & ~15
    data = bytearray(vd.m_DataSize or b"")
    if len(data) < offset:
        data.extend(b"\x00" * (offset - len(data)))
    # 2019+: BlendWeight = 4 float32; BlendIndices = 4 UInt32 (formato 10).
    # Um array estruturado grava os 32 bytes por vertice de uma vez; o loop
    # com struct.pack e a lista de BoneWeights4 custavam mais de 1 minuto.
    skin_dtype = np.dtype([("weights", "<f4", (4,)), ("indices", "<u4", (4,))])
    skin = np.empty(count, dtype=skin_dtype)
    skin["weights"] = weights
    skin["indices"] = indices
    data.extend(skin.tobytes())
    vd.m_DataSize = bytes(data)
    new_stream = stream_index
    vd.m_Channels = kept + [ChannelInfo(dimension=4, format=0, offset=0,
                                        stream=new_stream),
                            ChannelInfo(dimension=4, format=10, offset=16,
                                        stream=new_stream)]
    if getattr(vd, "m_Streams", None):
        from UnityPy.classes import StreamInfo
        vd.m_Streams = list(vd.m_Streams) + [StreamInfo(
            channelMask=(1 << 12) | (1 << 13), offset=offset, stride=32)]
    # Os canais 12/13 sao a fonte usada pelo Unity 6000; m_Skin era serializado
    # vazio e reconstruir milhares de objetos BoneWeights4 so custava tempo.
    _report(progress, "canais de pele adicionados (%d vertices, 4 pesos)" % count)
    return True


def _restore_skin(mesh, reference, progress=None, fit_info=None):
    """Copia pesos do esqueleto original para a malha estatica aplicada."""
    import numpy as np
    if (not _safe_len(getattr(reference, "vertices", None)) or
            not _safe_len(getattr(reference, "bone_indices", None))):
        _report(progress, "aviso: backup sem pesos de ossos; animacao nao pode ser restaurada")
        return False
    verts = _mesh_vertices(mesh)
    ref_verts = np.asarray(reference.vertices, dtype=np.float64)
    if not len(verts) or not len(ref_verts):
        _report(progress, "aviso: sem vertices para transferir pesos de ossos")
        return False

    # A malha ja chega alinhada de fit_mesh_to_aabb/fix_size. Aplicar a
    # transformacao novamente deslocava os vertices e mandava os pesos para
    # ossos errados (modelo deformado ou invisivel).
    aligned = verts
    nearest = _nearest_vertices(aligned, ref_verts)
    indices = reference.bone_indices[nearest]
    weights = reference.bone_weights[nearest]
    # Normaliza para garantir soma 1 (Unity exige).
    sums = weights.sum(axis=1)
    sums[sums <= 0] = 1.0
    weights = weights / sums[:, None]
    _append_skin_channels(mesh, indices, weights, progress)
    mesh.m_BindPose = copy.deepcopy(reference.m_BindPose)
    _copy_bone_metadata(mesh, reference, progress)
    mesh.save()
    _report(progress, "pesos de ossos transferidos do original (%d vertices)" % len(verts))
    return True


def _choose_fit_transform(src_lo, src_hi, dst_lo, dst_hi,
                          src_sample=None, ref_sample=None, progress=None):
    """Escolhe rotacao (nunca espelhamento) e escala entre duas malhas.

    GLB/OBJ sao Y-up; a malha original do jogo e Z-up. Trocar os eixos sem
    cuidado inverte a orientacao das faces e o modelo desaparece. Aqui so sao
    aceitas permutacoes com determinante +1 e e escolhida a que melhor alinha
    amostras de vertices com o backup original.
    """
    import itertools
    import numpy as np

    src_lo = np.asarray(src_lo, dtype=np.float64)
    src_hi = np.asarray(src_hi, dtype=np.float64)
    dst_lo = np.asarray(dst_lo, dtype=np.float64)
    dst_hi = np.asarray(dst_hi, dtype=np.float64)
    src_center = (src_lo + src_hi) / 2.0
    src_extent = (src_hi - src_lo) / 2.0
    dst_center = (dst_lo + dst_hi) / 2.0
    dst_extent = (dst_hi - dst_lo) / 2.0
    if not np.all(src_extent > 0) or not np.all(dst_extent > 0):
        return None

    def parity(perm):
        inv = sum(1 for i in range(3) for j in range(i + 1, 3)
                  if perm[i] > perm[j])
        return -1.0 if inv % 2 else 1.0

    use_ref = (ref_sample is not None and len(ref_sample) and
               src_sample is not None and len(src_sample))
    candidates = []
    for perm in itertools.permutations(range(3)):
        axes = list(perm)
        ratios = dst_extent / src_extent[axes]
        if not np.all(ratios > 0):
            continue
        logs = np.log(ratios)
        geom = float(np.exp(logs.mean()))
        spread = float(logs.max() - logs.min())
        for signs in itertools.product((1.0, -1.0), repeat=3):
            if parity(perm) * signs[0] * signs[1] * signs[2] <= 0:
                continue
            sg = np.asarray(signs)
            delta = dst_center - geom * sg * src_center[axes]
            score = spread
            if use_ref:
                moved = geom * (src_sample[:, axes] * sg) + delta
                diff = moved[:, None, :] - ref_sample[None, :, :]
                score = float(np.sqrt((diff * diff).sum(axis=2)).min(axis=1).mean())
            candidates.append((score, perm, signs, geom, ratios, spread, delta))
    if not candidates:
        return None

    best = min(candidates, key=lambda item: item[0])
    _, perm, signs, geom, ratios, spread, _ = best
    axes = list(perm)
    sg = np.asarray(signs)
    # escala uniforme com tolerancia: mantem proporcoes e chega perto do AABB
    scale = np.clip(ratios, geom * 0.7, geom * 1.3)
    extent = scale * src_extent[axes]
    delta = dst_center - scale * sg * src_center[axes]
    _report(progress, "eixos %s sinais %s escala (%.5f, %.5f, %.5f) "
            "uniforme=%.5f espalhamento=%.3f" %
            (perm, signs, scale[0], scale[1], scale[2], geom, spread))
    return {"perm": tuple(perm), "signs": tuple(float(s) for s in signs),
            "scale": tuple(float(s) for s in scale), "uniform": geom,
            "delta": tuple(float(d) for d in delta),
            "extent": tuple(float(e) for e in extent),
            "spread": spread, "score": float(best[0])}


def fit_mesh_to_aabb(mesh_obj, target_mesh, progress=None, parsed=None):
    """Alinha, rotaciona e escala a malha aplicada ao backup original.

    Use ``parsed`` quando outras alteracoes (bindposes, hashes) estiverem sendo
    feitas na mesma leitura: ``ObjectReader.read()`` sempre volta ao stream
    original e descarta alteracoes anteriores.
    """
    import numpy as np
    mesh = parsed if parsed is not None else mesh_obj.read()
    verts = _mesh_vertices(mesh)
    if len(verts):
        src_lo, src_hi = verts.min(axis=0), verts.max(axis=0)
    else:
        center, extent = _aabb_parts(mesh.m_LocalAABB)
        src_lo = np.asarray(center) - np.asarray(extent)
        src_hi = np.asarray(center) + np.asarray(extent)

    reference_vertices = getattr(target_mesh, "vertices", None)
    ref = None
    if reference_vertices is not None and len(reference_vertices):
        ref = np.asarray(reference_vertices, dtype=np.float64).reshape((-1, 3))
        dst_lo, dst_hi = ref.min(axis=0), ref.max(axis=0)
    else:
        dst_center, dst_extent = _aabb_parts(target_mesh.m_LocalAABB)
        dst_lo = np.asarray(dst_center) - np.asarray(dst_extent)
        dst_hi = np.asarray(dst_center) + np.asarray(dst_extent)

    def sample(points, limit=1200):
        if points is None or not len(points):
            return None
        idx = np.linspace(0, len(points) - 1, min(limit, len(points)),
                          dtype=np.int64)
        return points[idx]

    fit = _choose_fit_transform(src_lo, src_hi, dst_lo, dst_hi,
                                sample(verts), sample(ref), progress)
    if not fit:
        _report(progress, "AABB invalido; mantive a malha como veio do bundle")
        return None

    channels, streams = _vertex_stream_info(mesh)
    if not channels:
        _report(progress, "sem canais de vertice; nao foi possivel ajustar a escala")
        return None
    pos = next((i for i, c in enumerate(channels)
                if int(c.dimension) == 3 and int(c.format) == 0), None)
    if pos is None:
        _report(progress, "canal de posicao nao e float32; mantive a malha original")
        return None
    channel = channels[pos]
    stream_offset, stride = streams[int(channel.stream)]
    vd = mesh.m_VertexData
    count = int(vd.m_VertexCount)
    if stride <= 0 or count <= 0 or not vd.m_DataSize:
        _report(progress, "dados de vertice vazios; nao foi possivel ajustar a escala")
        return None

    start = stream_offset + int(channel.offset)
    if start + (count - 1) * stride + 12 > len(vd.m_DataSize):
        _report(progress, "stream de vertices inconsistente; mantive a malha original")
        return None

    data = bytearray(vd.m_DataSize)
    perm = fit["perm"]
    signs = fit["signs"]
    scale = fit["scale"]
    delta = fit["delta"]
    for index in range(count):
        off = start + index * stride
        x, y, z = struct.unpack_from("<fff", data, off)
        old = (x, y, z)
        struct.pack_into("<fff", data, off,
                         scale[0] * signs[0] * old[perm[0]] + delta[0],
                         scale[1] * signs[1] * old[perm[1]] + delta[1],
                         scale[2] * signs[2] * old[perm[2]] + delta[2])

    # Normais (canal 1) e tangentes (canal 2) acompanham a mesma rotacao;
    # sem isso a iluminacao fica errada e o modelo pode parecer ausente.
    for channel_index, components in ((1, 3), (2, 4)):
        if channel_index >= len(channels):
            continue
        ch = channels[channel_index]
        if int(ch.dimension) != components or int(ch.format) != 0:
            continue
        base, st = streams[int(ch.stream)]
        begin = base + int(ch.offset)
        if begin + (count - 1) * st + components * 4 > len(data):
            continue
        for index in range(count):
            off = begin + index * st
            vals = struct.unpack_from("<%df" % components, data, off)
            out = [vals[perm[k]] * signs[k] for k in range(3)]
            if components == 4:
                out.append(vals[3])
            struct.pack_into("<%df" % components, data, off, *out)

    vd.m_DataSize = bytes(data)
    center = (dst_lo + dst_hi) / 2.0
    aabb = mesh.m_LocalAABB
    aabb.m_Center.x, aabb.m_Center.y, aabb.m_Center.z = center
    aabb.m_Extent.x, aabb.m_Extent.y, aabb.m_Extent.z = fit["extent"]
    mesh.save()
    _report(progress, "AABB ajustado: escala (%.5f, %.5f, %.5f), centro "
            "(%.6f, %.6f, %.6f)" % (scale[0], scale[1], scale[2],
                                    center[0], center[1], center[2]))
    result = dict(fit)
    result["center"] = tuple(float(x) for x in center)
    return result


def _mesh_raw(mesh_obj, fit_info=None):
    """apos save() o UnityPy guarda os bytes em .data, nao no stream original."""
    if getattr(mesh_obj, "data", None):
        return mesh_obj.data
    return mesh_obj.get_raw_data()


def _copy_bone_metadata(mesh, reference, progress=None):
    """Copia hashes de ossos e AABBs por osso (essenciais na animacao)."""
    hashes = list(getattr(reference, "bone_hashes", []) or [])
    if hashes:
        mesh.m_BoneNameHashes = copy.deepcopy(hashes)
    aabbs = getattr(reference, "bones_aabb", []) or []
    if aabbs:
        mesh.m_BonesAABB = copy.deepcopy(aabbs)
    mesh.m_RootBoneNameHash = int(getattr(reference, "root_bone_hash", 0) or 0)
    _report(progress, "metadados de animacao copiados (%d hashes de ossos)" % len(hashes))
    return bool(hashes)


def _adapt_source_mesh(mesh_obj, target_obj, kind, source_bones, progress=None,
                       parsed=None):
    """Adequa o esqueleto da malha ao alvo, sem perder UVs nem o shader.

    - alvo skinned + malha estatica: copia os bindposes do alvo;
    - alvo estatico + malha skinned: remove os bindposes;
    - Os dois casos com o mesmo tipo sao deixados como estao.
    """
    if (kind == "skinned" and source_bones) or (kind == "static" and not source_bones):
        return False
    mesh = parsed if parsed is not None else mesh_obj.read()
    target = target_obj.read()
    if kind == "skinned":
        bindposes = copy.deepcopy(getattr(target, "m_BindPose", []) or [])
        if not bindposes:
            _report(progress, "alvo skinned sem bindposes; malha estatica mantida")
            return False
        mesh.m_BindPose = bindposes
        _copy_bone_metadata(mesh, target, progress)
        mesh.save()
        _report(progress, "bindposes do alvo copiados (%d ossos)" % len(bindposes))
    else:
        mesh.m_BindPose = []
        mesh.save()
        _report(progress, "bindposes removidos para alvo estatico")
    return True


def _renderer_holders(info):
    """IDs explicitos de renderer e de MeshFilter do alvo."""
    return list(info.get("renderers", ())) + list(info.get("mesh_filters", ()))


def _find_renderer_for_mesh(objs, mesh_id, holders=()):
    """Acha o renderer que usa a malha (MeshFilter ou SkinnedMeshRenderer)."""
    for oid in holders:
        obj = objs.get(int(oid))
        if obj is not None and "Renderer" in obj.type.name:
            return obj
    for obj in objs.values():
        if "Renderer" not in obj.type.name:
            continue
        try:
            if int(getattr(obj.read().m_Mesh, "m_PathID", 0) or 0) == int(mesh_id):
                return obj
        except Exception:
            pass
    return None


def _renderer_bones(obj):
    try:
        return [_pptr_dict(b) for b in (obj.read().m_Bones or [])]
    except Exception:
        return []


class _MeshReference:
    """AABB/bindposes/ossos originais, lidos do backup antes de qualquer patch."""

    def __init__(self, aabb, bindpose, bones=None, renderer_id=0, mesh_id=0,
                 bone_hashes=None, bones_aabb=None, root_bone_hash=0,
                 vertices=None, bone_indices=None, bone_weights=None):
        self.m_LocalAABB = aabb
        self.m_BindPose = bindpose
        self.bones = list(bones or [])
        self.renderer_id = int(renderer_id or 0)
        self.mesh_id = int(mesh_id or 0)
        self.bone_hashes = list(bone_hashes or [])
        self.bones_aabb = copy.deepcopy(bones_aabb) if bones_aabb else []
        self.root_bone_hash = int(root_bone_hash or 0)
        self.vertices = vertices
        self.bone_indices = bone_indices
        self.bone_weights = bone_weights

    def read(self):
        return self


def _original_reference(main_path, info, target_name, sa_objs, progress=None):
    """Localiza a malha original do alvo para usar como medida.

    Usar a malha atual como referencia faz o modelo crescer a cada troca: a
    segunda aplicacao ajusta contra a malha ja redimensionada. O backup
    `.premodel-<alvo>` guarda a medida verdadeira do player/mob.
    """
    UnityPy = _unitypy()
    backup = main_path + ".premodel-" + _backup_suffix(target_name)
    source = "assets atuais"
    objs = sa_objs
    if os.path.isfile(backup):
        try:
            env = UnityPy.load(backup)
            objs = {o.path_id: o for o in env.objects}
            source = "backup original"
        except Exception as exc:
            _report(progress, "aviso: backup ilegivel para referencia (%s)" % exc)
            objs = sa_objs

    if info["mode"] == "inplace":
        oid = int(info.get("mesh_id", 0))
    else:
        holder = next((int(x) for x in info.get("mesh_filters", ())
                       if int(x) in objs), 0)
        oid = int(objs[holder].read().m_Mesh.m_PathID) if holder else 0

    if oid not in objs or objs[oid].type.name != "Mesh":
        oid = int(info.get("mesh_id", 0))
    if oid not in objs or objs[oid].type.name != "Mesh":
        raise RuntimeError("nao encontrei a malha original do alvo %s" % target_name)

    ref = objs[oid].read()
    aabb = copy.deepcopy(ref.m_LocalAABB)
    bindpose = copy.deepcopy(getattr(ref, "m_BindPose", []) or [])
    renderer = _find_renderer_for_mesh(objs, oid, _renderer_holders(info))
    bones = _renderer_bones(renderer) if renderer else []
    renderer_id = renderer.path_id if renderer else 0
    vertices = _mesh_vertices(ref)
    bone_indices, bone_weights = _mesh_skin(ref)
    _, extent = _aabb_parts(aabb)
    _report(progress, "referencia (%s): mesh %d altura=%.6f bindposes=%d ossos=%d "
            "vertices=%d pesos=%d" %
            (source, oid, extent[1], len(bindpose), len(bones), len(vertices),
             len(bone_weights)))
    return _MeshReference(
        aabb, bindpose, bones, renderer_id, oid,
        getattr(ref, "m_BoneNameHashes", []) or [],
        getattr(ref, "m_BonesAABB", []) or [],
        getattr(ref, "m_RootBoneNameHash", 0),
        vertices, bone_indices, bone_weights)


def apply_model(folder, target_name, progress=None, fit=True, texture_path=None,
                target_triangles=0):
    """Aplica a pasta de modelo ao alvo. Retorna um resumo."""
    UnityPy = _unitypy()
    info = target_info(target_name)
    folder = os.path.abspath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        raise RuntimeError("pasta nao encontrada: %s" % folder)

    data_dir = _game_data_dir()
    bundle = prepare_model_folder(folder, progress, target_triangles)
    _report(progress, "lendo bundle: %s" % bundle)
    src_env = UnityPy.load(bundle)
    mesh = _pick_mesh(src_env, info["kind"])
    mesh_obj = mesh["obj"]
    mesh_score = mesh["score"]
    fit_info = None
    if info["kind"] == "skinned" and mesh["bones"]:
        _report(progress, "malha skinned: mantive o alinhamento dos ossos (sem ajuste de AABB)")
    elif not fit:
        _report(progress, "ajuste de AABB desligado; malha sera usada como veio do bundle")
    if texture_path:
        texture_path = os.path.abspath(os.path.expanduser(texture_path))
        if not os.path.isfile(texture_path):
            raise RuntimeError("arquivo de textura nao encontrado: %s" % texture_path)
        tex_src = texture_path
        tex_info = {"name": os.path.basename(texture_path),
                    "reasons": ["escolhida pelo usuario"]}
        _report(progress, "textura escolhida: %s" % tex_src)
    else:
        tex_src, tex_info = _pick_texture_detailed(src_env, folder, mesh_obj, progress)
        if tex_src is None:
            raise RuntimeError("nao encontrei textura no bundle nem PNG/JPG na pasta")
        _report(progress, "textura selecionada: %s (%s)" %
                (tex_info.get("name"), ",".join(tex_info.get("reasons") or [])))

    main_path = os.path.join(data_dir, info["file"])
    levels = [dict(lv) for lv in (info.get("levels") or [])]
    if info.get("level_file") and not any(lv.get("file") == info["level_file"] for lv in levels):
        levels.append({
            "file": info["level_file"],
            "mesh_filters": info.get("level_mesh_filters", ()),
            "renderers": info.get("level_renderers", ()),
        })
    paths = [main_path]
    for lv in levels:
        level_path = os.path.join(data_dir, lv.get("file", ""))
        if not os.path.isfile(level_path):
            raise RuntimeError("arquivo do nivel nao encontrado: %s" % level_path)
        if level_path not in paths:
            paths.append(level_path)

    _backup_files(paths, target_name)
    _report(progress, "backup .premodel-%s criado" % _backup_suffix(target_name))

    envs = {}
    assets = {}
    for p in paths:
        envs[p] = UnityPy.load(p)
        assets[p] = envs[p].assets[0]

    sa = assets[main_path]
    sa_objs = {o.path_id: o for o in envs[main_path].objects}
    PPtr = _pptr_cls()
    reference = _original_reference(main_path, info, target_name, sa_objs, progress)

    if info["mode"] == "inplace":
        mesh_id = info["mesh_id"]
        if mesh_id not in sa_objs:
            raise RuntimeError("mesh %d nao encontrada em %s" % (mesh_id, info["file"]))
        target_obj = sa_objs[mesh_id]
        skip_fit = info["kind"] == "skinned" and mesh["bones"]
        parsed = mesh_obj.read()
        if fit and not skip_fit:
            fit_info = fit_mesh_to_aabb(mesh_obj, reference, progress, parsed)
        _adapt_source_mesh(mesh_obj, reference, info["kind"],
                           mesh["bones"], progress, parsed)
        if info["kind"] == "skinned" and not mesh["bones"]:
            _restore_skin(parsed, reference, progress, fit_info)
        sa_objs[mesh_id].set_raw_data(_mesh_raw(mesh_obj, fit_info))
        sa.mark_changed()
        _report(progress, "mesh %d substituida (%d vertices, %d bones)" %
                (mesh_id, mesh["verts"], mesh["bones"]))

        tex_id = _next_id(sa)
        template = _template_texture(sa_objs)
        _make_texture(sa, template, tex_id, tex_src)
        _write_texture_signature(main_path, target_name,
                                 _texture_source_signature(tex_src))
        _report(progress, "textura %d criada" % tex_id)

        p_local = PPtr(m_FileID=0, m_PathID=tex_id, assetsfile=sa)
        for mid in info["material_ids"]:
            if mid not in sa_objs:
                continue
            mat = sa_objs[mid].read()
            for key, prop in mat.m_SavedProperties.m_TexEnvs:
                if key in ("_BaseMap", "_MainTex"):
                    prop.m_Texture = p_local
            for key, col in mat.m_SavedProperties.m_Colors:
                if key in ("_BaseColor", "_Color"):
                    col.r = col.g = col.b = col.a = 1.0
            mat.save()
        _save_assets(sa, main_path, envs[main_path])

    elif info["mode"] == "dedicated":
        # malha, textura e material exclusivos -> nao mexe nos monstros BaseHuman
        new_mesh = _next_id(sa)
        template_mesh = sa_objs.get(info.get("mesh_id", 70)) or next(
            o for o in envs[main_path].objects if o.type.name == "Mesh")
        skip_fit = info["kind"] == "skinned" and mesh["bones"]
        parsed = mesh_obj.read()
        if fit and not skip_fit:
            fit_info = fit_mesh_to_aabb(mesh_obj, reference, progress, parsed)
        _adapt_source_mesh(mesh_obj, reference, info["kind"],
                           mesh["bones"], progress, parsed)
        if info["kind"] == "skinned" and not mesh["bones"]:
            _restore_skin(parsed, reference, progress, fit_info)
        _clone_reader(sa, template_mesh, new_mesh, _mesh_raw(mesh_obj, fit_info))

        new_tex = _next_id(sa)
        _make_texture(sa, _template_texture(sa_objs), new_tex, tex_src)
        _write_texture_signature(main_path, target_name,
                                 _texture_source_signature(tex_src))

        new_mat = _next_id(sa)
        mat_template = sa_objs.get(info["template_material"])
        if mat_template is None:
            raise RuntimeError("material template %d ausente" % info["template_material"])
        _make_material(sa, mat_template, new_mat, new_tex,
                       "JadeModel_" + _backup_suffix(target_name))
        _report(progress, "objetos dedicados: mesh=%d tex=%d mat=%d" %
                (new_mesh, new_tex, new_mat))

        p_mesh = PPtr(m_FileID=0, m_PathID=new_mesh, assetsfile=sa)
        p_mat = PPtr(m_FileID=0, m_PathID=new_mat, assetsfile=sa)
        holders = set(info["mesh_filters"])
        for oid in info["mesh_filters"]:
            if oid in sa_objs:
                _set_obj_pptr(sa_objs[oid], "m_Mesh", p_mesh)
        for oid in info["renderers"]:
            if oid in sa_objs:
                _set_material_pptr(sa_objs[oid], p_mat,
                                   mesh=p_mesh if oid in holders else None)
        _save_assets(sa, main_path, envs[main_path])

        # Instancias posicionadas nas cenas usam referencias externas para
        # sharedassets0 (m_FileID é 1-based na lista de externals).
        for lv in levels:
            lv_path = os.path.join(data_dir, lv.get("file", ""))
            lv_assets = assets[lv_path]
            ext_id = None
            for i, ext in enumerate(lv_assets.externals, 1):
                if str(getattr(ext, "path", "")).endswith("sharedassets0.assets"):
                    ext_id = i
                    break
            if ext_id is None:
                _report(progress, "aviso: sharedassets0 nao e externo de %s; cena ignorada" %
                        os.path.basename(lv_path))
                continue
            lv_objs = {o.path_id: o for o in envs[lv_path].objects}
            p_mesh_ext = PPtr(m_FileID=ext_id, m_PathID=new_mesh, assetsfile=lv_assets)
            p_mat_ext = PPtr(m_FileID=ext_id, m_PathID=new_mat, assetsfile=lv_assets)
            holders = set(lv.get("mesh_filters", ()))
            changed = False
            for oid in lv.get("mesh_filters", ()):
                if oid in lv_objs:
                    _set_obj_pptr(lv_objs[oid], "m_Mesh", p_mesh_ext)
                    changed = True
            for oid in lv.get("renderers", ()):
                if oid in lv_objs:
                    _set_material_pptr(lv_objs[oid], p_mat_ext,
                                       mesh=p_mesh_ext if oid in holders else None)
                    changed = True
            _save_assets(lv_assets, lv_path, envs[lv_path])
            _report(progress, "instancias de %s atualizadas%s" %
                    (os.path.basename(lv_path), "" if changed else " (nenhum objeto)"))
    else:
        raise RuntimeError("modo de patch desconhecido: %s" % info["mode"])

    _MOB_CACHE.pop(data_dir, None)
    return {
        "target": target_name,
        "bundle": bundle,
        "mesh_source": mesh_obj.path_id,
        "mesh_score": mesh_score,
        "mesh_verts": mesh["verts"],
        "mesh_bones": mesh["bones"],
        "fit": fit_info,
        "texture_source": getattr(tex_src, "path_id", tex_src),
        "texture_info": tex_info,
        "files": paths,
        "backup": [p + ".premodel-" + _backup_suffix(target_name) for p in paths],
    }


def _template_texture(sa_objs):
    candidates = []
    for oid, obj in sa_objs.items():
        if obj.type.name != "Texture2D" or oid in PROTECTED_TEXTURES:
            continue
        try:
            t = obj.read()
        except Exception:
            continue
        if int(t.m_Width or 0) <= 0:
            continue
        pref = 2 if oid == 99999 else 0
        if getattr(t, "m_StreamData", None) is None or not getattr(t.m_StreamData, "path", ""):
            pref += 1
        candidates.append((pref, int(t.m_Width) * int(t.m_Height), obj))
    if not candidates:
        raise RuntimeError("sem Texture2D para usar como template")
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidates[0][2]


def restore_model(target_name, progress=None):
    info = target_info(target_name)
    data_dir = _game_data_dir()
    levels = [dict(lv) for lv in (info.get("levels") or [])]
    if info.get("level_file") and not any(lv.get("file") == info["level_file"] for lv in levels):
        levels.append({"file": info["level_file"]})
    paths = [os.path.join(data_dir, info["file"])]
    for lv in levels:
        level_path = os.path.join(data_dir, lv.get("file", ""))
        if level_path not in paths:
            paths.append(level_path)
    suffix = _backup_suffix(target_name)
    for p in paths:
        b = p + ".premodel-" + suffix
        if not os.path.isfile(b):
            raise RuntimeError("sem backup para '%s': %s" % (target_name, b))
        shutil.copy2(b, p)
        signature = _texture_sig_path(p, target_name)
        if os.path.isfile(signature):
            os.remove(signature)
        _report(progress, "restaurado: %s" % os.path.basename(p))
    _MOB_CACHE.pop(data_dir, None)
    return paths


# ---------------------------------------------------------------------------
# ferramentas de diagnostico/correcao (usadas pelos botoes da interface)
# ---------------------------------------------------------------------------

def _open_target_env(target_name, progress=None):
    UnityPy = _unitypy()
    info = target_info(target_name)
    data_dir = _game_data_dir()
    path = os.path.join(data_dir, info["file"])
    env = UnityPy.load(path)
    objs = {o.path_id: o for o in env.objects}
    reference = _original_reference(path, info, target_name, objs, progress)
    return info, data_dir, path, env, env.assets[0], objs, reference


def _current_mesh_reader(objs, info):
    if info["mode"] == "inplace":
        oid = int(info["mesh_id"])
    else:
        holder = next((int(x) for x in info.get("mesh_filters", ())
                       if int(x) in objs), 0)
        if not holder:
            raise RuntimeError("renderer do alvo nao encontrado")
        oid = int(objs[holder].read().m_Mesh.m_PathID)
    obj = objs.get(oid)
    if obj is None or obj.type.name != "Mesh":
        raise RuntimeError("malha atual do alvo nao encontrada (path %d)" % oid)
    return obj


def _material_ids(objs, info, mesh_id):
    if info["mode"] == "inplace":
        return [int(x) for x in (info.get("material_ids") or [])]
    renderer = _find_renderer_for_mesh(objs, mesh_id, _renderer_holders(info))
    if renderer is None:
        return []
    return [int(getattr(m, "m_PathID", 0))
            for m in (renderer.read().m_Materials or [])]


def _mesh_stats(mesh_obj):
    import numpy as np
    mesh = mesh_obj.read()
    center, extent = _aabb_parts(mesh.m_LocalAABB)
    tris = sum(int(s.indexCount) for s in (mesh.m_SubMeshes or [])) // 3
    try:
        handler = _mesh_handler(mesh)
        verts = np.asarray(handler.m_Vertices or [], dtype=np.float64).reshape((-1, 3))
        uv = np.asarray(getattr(handler, "m_UV0", None) or [],
                        dtype=np.float64).reshape((-1, 2))
        indices = np.asarray(getattr(handler, "m_BoneIndices", None) or [],
                             dtype=np.int64).reshape((-1, 4))
        weights = np.asarray(getattr(handler, "m_BoneWeights", None) or [],
                             dtype=np.float64).reshape((-1, 4))
    except Exception:
        verts = uv = indices = weights = np.zeros((0, 3), dtype=np.float64)
    if len(verts):
        real_lo, real_hi = verts.min(axis=0), verts.max(axis=0)
        real_center = (real_lo + real_hi) / 2.0
        real_extent = (real_hi - real_lo) / 2.0
    else:
        real_center = np.asarray(center, dtype=np.float64)
        real_extent = np.asarray(extent, dtype=np.float64)
    return {
        "mesh": mesh_obj.path_id,
        "vertices": int(getattr(mesh.m_VertexData, "m_VertexCount", 0) or 0),
        "triangles": tris,
        "bindposes": len(getattr(mesh, "m_BindPose", []) or []),
        "center": [round(x, 6) for x in center],
        "extent": [round(x, 6) for x in extent],
        "real_center": [round(float(x), 6) for x in real_center],
        "real_extent": [round(float(x), 6) for x in real_extent],
        "skin_vertices": int(len(weights)),
        "skin_weight_sum_error": (float(np.max(np.abs(weights.sum(axis=1) - 1.0)))
                                  if len(weights) else None),
        "skin_index_min": int(indices.min()) if len(indices) else None,
        "skin_index_max": int(indices.max()) if len(indices) else None,
        "uv_vertices": int(len(uv)),
        "uv_range": ([round(float(x), 4) for x in uv.min(axis=0)],
                     [round(float(x), 4) for x in uv.max(axis=0)]) if len(uv) else None,
        "bindpose_signature": _matrix_signature(getattr(mesh, "m_BindPose", []) or []),
        "bone_hash_signature": _ints_signature(getattr(mesh, "m_BoneNameHashes", []) or []),
        "bones_aabb_signature": _aabbs_signature(getattr(mesh, "m_BonesAABB", []) or []),
        "root_bone_hash": int(getattr(mesh, "m_RootBoneNameHash", 0) or 0),
    }


def _texture_mean(objs, tex_id):
    obj = objs.get(int(tex_id))
    if obj is None or obj.type.name != "Texture2D":
        return None
    try:
        from PIL import ImageStat
        img = _decode_texture(obj.read()).convert("RGB")
        img.thumbnail((96, 96))
        return [round(x, 1) for x in ImageStat.Stat(img).mean]
    except Exception:
        return None


def _current_texture_id(objs, info, mesh_id):
    for mid in _material_ids(objs, info, mesh_id):
        obj = objs.get(mid)
        if obj is None or obj.type.name != "Material":
            continue
        try:
            mat = obj.read()
            for key, prop in mat.m_SavedProperties.m_TexEnvs:
                if key in ("_MainTex", "_BaseMap"):
                    tid = int(getattr(prop.m_Texture, "m_PathID", 0) or 0)
                    if tid:
                        return tid
        except Exception:
            pass
    return 0


def inspect_model(target_name, progress=None):
    """Checa tamanho, poligonos, ossos e textura do alvo ja aplicado."""
    import numpy as np
    info, _, path, env, _, objs, reference = _open_target_env(target_name, progress)
    try:
        mesh_obj = _current_mesh_reader(objs, info)
        current = _mesh_stats(mesh_obj)
        current["texture"] = _current_texture_id(objs, info, mesh_obj.path_id)
        current["texture_mean"] = _texture_mean(objs, current["texture"])
        renderer = _find_renderer_for_mesh(objs, mesh_obj.path_id,
                                           _renderer_holders(info))
        current["renderer"] = renderer.path_id if renderer else 0
        current["bones"] = len(_renderer_bones(renderer)) if renderer else 0
        current["bone_hashes"] = len(
            getattr(mesh_obj.read(), "m_BoneNameHashes", []) or [])

        reference_vertices = getattr(reference, "vertices", None)
        if reference_vertices is not None and len(reference_vertices):
            orig_lo, orig_hi = (reference_vertices.min(axis=0),
                                reference_vertices.max(axis=0))
            orig_center = (orig_lo + orig_hi) / 2.0
            orig_extent = (orig_hi - orig_lo) / 2.0
        else:
            orig_center, orig_extent = _aabb_parts(reference.m_LocalAABB)
            orig_center = np.asarray(orig_center, dtype=float)
            orig_extent = np.asarray(orig_extent, dtype=float)
        original = {
            "mesh": reference.mesh_id,
            "extent": [round(float(x), 6) for x in orig_extent],
            "real_extent": [round(float(x), 6) for x in orig_extent],
            "bindposes": len(reference.m_BindPose),
            "bones": len(reference.bones),
            "bone_hashes": len(reference.bone_hashes),
            "skin_vertices": _safe_len(getattr(reference, "bone_weights", None)),
            "bindpose_signature": _matrix_signature(reference.m_BindPose),
            "bone_hash_signature": _ints_signature(reference.bone_hashes),
            "bones_aabb_signature": _aabbs_signature(reference.bones_aabb),
            "root_bone_hash": int(getattr(reference, "root_bone_hash", 0) or 0),
        }
        warnings = []
        ratios = []
        for index, axis in enumerate(("largura", "altura", "profundidade")):
            if orig_extent[index] > 0:
                value = current["real_extent"][index] / float(orig_extent[index])
                ratios.append(value)
                if abs(value - 1.0) > 0.15:
                    warnings.append("TAMANHO: %s atual %.2fx do original" %
                                    (axis, value))
        ratio = ratios[1] if len(ratios) > 1 else 0.0
        center_delta = max(abs(current["real_center"][i] - float(orig_center[i]))
                           for i in range(3))
        if center_delta > float(orig_extent[1]) * 0.25:
            warnings.append("TAMANHO: centro deslocado %.6f do original" % center_delta)
        if current["bindposes"] != original["bindposes"]:
            warnings.append("OSSOS: bindposes %d (original %d)" %
                            (current["bindposes"], original["bindposes"]))
        elif (original["bindpose_signature"] and
              current["bindpose_signature"] != original["bindpose_signature"]):
            warnings.append("OSSOS: matrizes de bindpose diferentes do original")
        if current["bones"] != original["bones"]:
            warnings.append("OSSOS: renderer com %d bones (original %d)" %
                            (current["bones"], original["bones"]))
        if original["skin_vertices"] and current["skin_vertices"] < int(
                original["skin_vertices"] * 0.8):
            warnings.append("ANIMACAO: malha com %d vertices com peso de osso "
                            "(original %d) - sem animacao" %
                            (current["skin_vertices"], original["skin_vertices"]))
        if current["skin_weight_sum_error"] is not None and \
                current["skin_weight_sum_error"] > 0.05:
            warnings.append("ANIMACAO: soma dos pesos de osso diverge de 1 "
                            "(erro maximo %.3f)" % current["skin_weight_sum_error"])
        if current["skin_index_max"] is not None and current["bindposes"] and \
                current["skin_index_max"] >= current["bindposes"]:
            warnings.append("ANIMACAO: indice de osso %d fora do intervalo "
                            "(%d bindposes)" % (current["skin_index_max"],
                                                current["bindposes"]))
        if (original["bone_hash_signature"] and
                current["bone_hash_signature"] != original["bone_hash_signature"]):
            warnings.append("ANIMACAO: hashes de ossos diferentes do original")
        if (original["bones_aabb_signature"] and
                current["bones_aabb_signature"] != original["bones_aabb_signature"]):
            warnings.append("ANIMACAO: AABBs dos ossos diferentes do original")
        if current["root_bone_hash"] != original["root_bone_hash"]:
            warnings.append("ANIMACAO: osso raiz diferente do original")
        if current["bone_hashes"] != original["bone_hashes"]:
            warnings.append("ANIMACAO: hashes de ossos %d (original %d)" %
                            (current["bone_hashes"], original["bone_hashes"]))

        expected_sig = _read_texture_signature(path, target_name)
        tex_obj = objs.get(int(current["texture"]))
        actual_sig = _texture_object_signature(tex_obj) if tex_obj else ""
        sig_ok = None
        if expected_sig:
            sig_ok = bool(actual_sig) and actual_sig == expected_sig
            if not sig_ok:
                warnings.append("TEXTURA: textura no material diferente da escolhida")
        current["texture_signature_ok"] = sig_ok
        mean = current["texture_mean"]
        if mean:
            r, g, b = mean
            if b > r + 30 and b > g + 20 and b > 125:
                warnings.append("TEXTURA: parece normal map (azul dominante)")
            elif max(mean) - min(mean) < 12 and max(mean) < 40:
                warnings.append("TEXTURA: parece mascara/ORM (cinza escuro)")
        uv_range = current.get("uv_range")
        if uv_range and max(uv_range[1][i] - uv_range[0][i] for i in (0, 1)) < 0.02:
            warnings.append("TEXTURA: UVs degenerados (textura nao mapeia o modelo)")
        result = {"target": target_name, "label": info["label"],
                  "kind": info["kind"], "current": current,
                  "original": original, "size_ratio": round(ratio, 4),
                  "size_ratios": [round(float(x), 4) for x in ratios],
                  "warnings": warnings, "file": path}
        for line in warnings:
            _report(progress, "AVISO: " + line)
        _report(progress, "verificado: mesh=%d vertices=%d triangulos=%d "
                "limites reais=%s (original %s) textura=%d media=%s "
                "ossos=%d/%d pesos=%d/%d" %
                (current["mesh"], current["vertices"], current["triangles"],
                 current["real_extent"], original["real_extent"],
                 current["texture"], current["texture_mean"],
                 current["bones"], original["bones"],
                 current["skin_vertices"], original["skin_vertices"]))
        return result
    finally:
        _close_env_streams(env)


def _backup_check_files(paths, target_name):
    suffix = ".precheck-" + _backup_suffix(target_name)
    for path in paths:
        backup = path + suffix
        if not os.path.isfile(backup):
            shutil.copy2(path, backup)


def fix_size(target_name, progress=None):
    """Reajusta a malha aplicada para o AABB original do player/mob."""
    info, data_dir, path, env, sa, objs, reference = _open_target_env(target_name, progress)
    try:
        mesh_obj = _current_mesh_reader(objs, info)
        _backup_check_files([path], target_name)
        result = fit_mesh_to_aabb(mesh_obj, reference, progress)
        if result is None:
            raise RuntimeError("nao foi possivel ajustar o tamanho desta malha")
        _save_assets(sa, path, env)
        _MOB_CACHE.pop(data_dir, None)
        _report(progress, "tamanho corrigido: %s" % target_name)
        return inspect_model(target_name, progress)
    finally:
        _close_env_streams(env)


def fix_bones(target_name, progress=None):
    """Restaura bindposes e a lista de bones do esqueleto original."""
    info, data_dir, path, env, sa, objs, reference = _open_target_env(target_name, progress)
    try:
        mesh_obj = _current_mesh_reader(objs, info)
        mesh = mesh_obj.read()
        if not reference.m_BindPose:
            raise RuntimeError("o original nao tem bindposes para copiar")
        _backup_check_files([path], target_name)
        if getattr(reference, "bone_indices", None) is None or not len(reference.bone_indices):
            mesh.m_BindPose = copy.deepcopy(reference.m_BindPose)
            _copy_bone_metadata(mesh, reference, progress)
            mesh.save()
        else:
            _restore_skin(mesh, reference, progress)
        if reference.renderer_id and reference.renderer_id in objs:
            renderer = objs[reference.renderer_id]
            tree = renderer.read_typetree()
            tree["m_Bones"] = [dict(b) for b in reference.bones]
            renderer.save_typetree(tree)
            _report(progress, "lista de bones restaurada (%d)" % len(reference.bones))
        else:
            renderer = _find_renderer_for_mesh(objs, mesh_obj.path_id,
                                               _renderer_holders(info))
            if renderer and reference.bones:
                tree = renderer.read_typetree()
                tree["m_Bones"] = [dict(b) for b in reference.bones]
                renderer.save_typetree(tree)
                _report(progress, "lista de bones restaurada (%d)" % len(reference.bones))
        _save_assets(sa, path, env)
        _MOB_CACHE.pop(data_dir, None)
        _report(progress, "bindposes restaurados (%d)" % len(reference.m_BindPose))
        return inspect_model(target_name, progress)
    finally:
        _close_env_streams(env)


def fix_texture(target_name, folder=None, texture_path=None, progress=None):
    """Troca apenas a textura do material do alvo, sem mexer na malha."""
    UnityPy = _unitypy()
    info, data_dir, path, env, sa, objs, reference = _open_target_env(target_name, progress)
    src_env = None
    try:
        if texture_path:
            texture_path = os.path.abspath(os.path.expanduser(texture_path))
            if not os.path.isfile(texture_path):
                raise RuntimeError("textura nao encontrada: %s" % texture_path)
            source = texture_path
        else:
            if not folder:
                raise RuntimeError("escolha uma textura ou informe a pasta do modelo")
            folder = os.path.abspath(os.path.expanduser(folder))
            bundle = _find_bundle(folder, progress)
            if not bundle:
                raise RuntimeError("nao encontrei bundle na pasta: %s" % folder)
            src_env = UnityPy.load(bundle)
            source, tex_info = _pick_texture_detailed(src_env, folder, None, progress)
            if source is None:
                raise RuntimeError("nao encontrei textura de cor no bundle")
            _report(progress, "textura selecionada: %s (%s)" %
                    (tex_info.get("name"), ",".join(tex_info.get("reasons") or [])))

        mesh_obj = _current_mesh_reader(objs, info)
        mats = _material_ids(objs, info, mesh_obj.path_id)
        if not mats:
            raise RuntimeError("material do alvo nao encontrado")
        _backup_check_files([path], target_name)
        new_tex = _next_id(sa)
        _make_texture(sa, _template_texture(objs), new_tex, source)
        _write_texture_signature(path, target_name,
                                 _texture_source_signature(source))
        PPtr = _pptr_cls()
        changed = 0
        for mid in mats:
            mat_obj = objs.get(mid)
            if mat_obj is None or mat_obj.type.name != "Material":
                continue
            mat = mat_obj.read()
            for key, prop in mat.m_SavedProperties.m_TexEnvs:
                if key in ("_MainTex", "_BaseMap"):
                    prop.m_Texture = PPtr(m_FileID=0, m_PathID=new_tex, assetsfile=sa)
            for key, col in mat.m_SavedProperties.m_Colors:
                if key in ("_BaseColor", "_Color"):
                    col.r = col.g = col.b = col.a = 1.0
            mat.save()
            changed += 1
        if not changed:
            raise RuntimeError("nenhum material foi alterado")
        _save_assets(sa, path, env)
        _MOB_CACHE.pop(data_dir, None)
        _report(progress, "textura corrigida: textura=%d material(is)=%d" %
                (new_tex, changed))
        return inspect_model(target_name, progress)
    finally:
        _close_env_streams(env)
        if src_env is not None:
            _close_env_streams(src_env)

