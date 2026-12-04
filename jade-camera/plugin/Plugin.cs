using BepInEx;
using BepInEx.Unity.IL2CPP;
using BepInEx.Logging;
using UnityEngine;
using Il2CppInterop.Runtime.Injection;
using System;
using System.IO;
using System.Globalization;

namespace JadeCameraOrbit;

[BepInPlugin("jade.camera.orbit", "JadeCameraOrbit", "1.0.0")]
public class Plugin : BasePlugin
{
    internal static ManualLogSource LogSrc;

    public override void Load()
    {
        LogSrc = Log;
        ClassInjector.RegisterTypeInIl2Cpp<OrbitBehaviour>();
        var go = new GameObject("JadeCameraOrbit");
        GameObject.DontDestroyOnLoad(go);
        go.hideFlags = HideFlags.HideAndDontSave;
        go.AddComponent<OrbitBehaviour>();
        Log.LogInfo("JadeCameraOrbit carregado (yaw via arquivo). Segure botão do meio (mouse_look) para orbitar.");
    }
}

public class OrbitBehaviour : MonoBehaviour
{
    private float distance = 10f;
    private float height = 1.0f;
    private float pitch = 15f;
    private Transform player;
    private float nextPlayerScan = 0f;
    private float lastLog = 0f;
    private Vector3 smoothPos;
    private Vector3 smoothTarget;
    private bool smoothInit = false;
    private Vector3 lastTarget;
    private bool hasLast = false;
    private bool disabledCamScripts = false;
    private bool dumped = false;
    private float nextDump = 0f;
    private int lastCamCount = -1;

    private void DumpCameras()
    {
        try
        {
            // candidatos a player
            try {
                Vector3 botPos; bool hasBot = TryReadBotState(out botPos);
                var allObjs = GameObject.FindObjectsOfType<GameObject>();
                int nCand=0;
                foreach (var go in allObjs)
                {
                    if (go == null) continue;
                    var name = go.name ?? "";
                    if (name.Length == 0) continue;
                    var pos = go.transform.position;
                    bool near = hasBot && Vector3.Distance(pos, botPos) < 8f;
                    bool interesting = near ||
                                       name.IndexOf("Player", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                       name.IndexOf("Local", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                       name.IndexOf("Hero", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                       name.IndexOf("Character", StringComparison.OrdinalIgnoreCase) >= 0;
                    if (!interesting) continue;
                    Plugin.LogSrc.LogInfo($"PLAYER-CAND name={name} pos=({pos.x:F1},{pos.y:F1},{pos.z:F1}) active={go.activeInHierarchy} near={near}");
                    nCand++; if (nCand>120) break;
                }
                Plugin.LogSrc.LogInfo("PLAYER-CAND count="+nCand+" hasBot="+hasBot);
            } catch (Exception e) { Plugin.LogSrc.LogWarning("DumpPlayers: "+e.Message); }
            var cams = Camera.allCameras;
            Plugin.LogSrc.LogInfo("=== CAMERAS === count=" + cams.Length);
            foreach (var c in cams)
            {
                if (c == null) continue;
                Plugin.LogSrc.LogInfo($"CAM name={c.name} tag={c.tag} enabled={c.enabled} main={(Camera.main==c)} pos={c.transform.position}");
                var bs = c.GetComponents<MonoBehaviour>();
                foreach (var b in bs)
                {
                    if (b == null) continue;
                    Plugin.LogSrc.LogInfo($"  CAM-BEH {c.name}: {b.GetType().FullName} enabled={b.enabled}");
                }
            }
            // procura behaviours suspeitos em cena
            var all = GameObject.FindObjectsOfType<MonoBehaviour>();
            int n=0;
            foreach (var b in all)
            {
                if (b == null) continue;
                var tn = b.GetType().FullName ?? b.GetType().Name;
                if (tn.IndexOf("Camera", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    tn.IndexOf("Follow", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    tn.IndexOf("Orbit", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    tn.IndexOf("LookAt", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    Plugin.LogSrc.LogInfo($"  SCENE-CAM-BEH: {tn} enabled={b.enabled} go={b.gameObject.name}");
                    n++; if (n>120) break;
                }
            }
            // parent chain
            foreach (var c in Camera.allCameras)
            {
                if (c == null) continue;
                var t = c.transform;
                int depth = 0;
                while (t != null && depth < 8)
                {
                    var p = t.parent;
                    string pn = p != null ? p.name : "(root)";
                    Plugin.LogSrc.LogInfo($"HIER {c.name} depth={depth} name={t.name} parent={pn} localPos={t.localPosition} worldPos={t.position}");
                    if (p != null)
                    {
                        var pbs = p.GetComponents<MonoBehaviour>();
                        foreach (var b in pbs)
                        {
                            if (b == null) continue;
                            Plugin.LogSrc.LogInfo($"  PARENT-BEH {p.name}: {b.GetType().FullName} enabled={b.enabled}");
                        }
                    }
                    t = p;
                    depth++;
                }
            }
            Plugin.LogSrc.LogInfo("=== FIM CAMERAS ===");
        }
        catch (Exception e) { Plugin.LogSrc.LogError("DumpCameras: " + e); }
    }

    private bool skyApplied = false;
    private float nextSkyTry = 0f;

    private void TryApplySky()
    {
        try
        {
            var cam = Camera.main;
            if (cam == null) return;
            cam.clearFlags = CameraClearFlags.Skybox;
            // tenta skybox procedural se não houver
            if (RenderSettings.skybox == null)
            {
                Shader shader = Shader.Find("Skybox/Procedural");
                if (shader == null) shader = Shader.Find("Skybox/6 Sided");
                if (shader == null) shader = Shader.Find("Skybox/Cubemap");
                if (shader != null)
                {
                    var mat = new Material(shader);
                    RenderSettings.skybox = mat;
                    Plugin.LogSrc.LogInfo("Sky aplicado com shader: " + shader.name);
                }
                else
                {
                    // fallback: cor de céu simples
                    cam.clearFlags = CameraClearFlags.SolidColor;
                    cam.backgroundColor = new Color(0.45f, 0.7f, 1.0f, 1f);
                    Plugin.LogSrc.LogInfo("Sky shader nao encontrado; usando cor de céu.");
                }
            }
            skyApplied = true;
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Sky: " + e.Message); }
    }

    private void LateUpdate()
    {
        try
        {
            if (!skyApplied && Time.time > nextSkyTry) { nextSkyTry = Time.time + 3f; TryApplySky(); }
            if (!dumped && Time.time > 8f) { dumped = true; DumpCameras(); }

            var allCams = Camera.allCameras;
            if (allCams == null || allCams.Length == 0) return;

            // desativa scripts em todas as cameras (evita conflitos), mas preserva overlay de nomes/HP
            foreach (var cam2 in allCams)
            {
                if (cam2 == null) continue;
                if (cam2.name == "Ungraded Player Names") continue;
                try {
                    var bhs = cam2.GetComponents<MonoBehaviour>();
                    foreach (var b in bhs) { if (b == null) continue; var tn=b.GetType().Name; if (tn=="OrbitBehaviour") continue; if (b.enabled) b.enabled=false; }
                } catch { }
            }

            // controla só camera de gameplay (evita quebrar camera do mapa/M)
            var cams = new System.Collections.Generic.List<Camera>();
            foreach (var cam in allCams)
            {
                if (cam == null) continue;
                bool isMain = false;
                try { isMain = cam.CompareTag("MainCamera"); } catch { }
                if (isMain || cam.name == "Main Camera")
                    cams.Add(cam);
            }
            if (cams.Count == 0)
            {
                // fallback
                var m = Camera.main; if (m != null) cams.Add(m);
            }

            foreach (var cam in cams)
            {
                if (cam == null) continue;
                if (!disabledCamScripts || Time.frameCount % 300 == 0)
                {
                    bool first = !disabledCamScripts;
                    try
                    {
                        // solta a camera do CameraRig para o rig não sobrescrever posição
                        if (cam.transform.parent != null)
                        {
                            Plugin.LogSrc.LogInfo("Desparentando camera: " + cam.name + " de " + cam.transform.parent.name);
                            cam.transform.SetParent(null, true);
                        }

                        // desativa scripts na camera
                        var behaviours = cam.GetComponents<MonoBehaviour>();
                        foreach (var b in behaviours)
                        {
                            if (b == null) continue;
                            var tn = b.GetType().Name;
                            if (tn == "OrbitBehaviour") continue;
                            if (b.enabled) { b.enabled = false; if (first) Plugin.LogSrc.LogInfo("Desativado script no camera: " + cam.name + " :: " + tn); }
                        }
                    }
                    catch (Exception e) { Plugin.LogSrc.LogWarning("disable cam scripts: " + e.Message); }
                }
            }
            disabledCamScripts = true;

            float yawDeg = ReadYawDegrees();

            if (player == null && Time.time >= nextPlayerScan)
            {
                player = FindPlayer();
                nextPlayerScan = Time.time + 2f;
            }

            Vector3 target;
            if (player != null)
            {
                target = player.position;
            }
            else if (TryReadBotState(out var botPos))
            {
                target = botPos;
            }
            else
            {
                // sem alvo: não força câmera para longe
                return;
            }

            // 3a pessoa: orbita ao redor do player (player no centro)
            Quaternion rot = Quaternion.Euler(pitch, yawDeg, 0f);
            Vector3 lookTarget = target + Vector3.up * 1.0f;
            Vector3 desired = target + rot * new Vector3(0f, 0f, -distance) + Vector3.up * height;
            if (!smoothInit) { smoothPos = desired; smoothTarget = lookTarget; smoothInit = true; }
            float t = 1f - Mathf.Exp(-20f * Time.deltaTime);
            smoothPos = Vector3.Lerp(smoothPos, desired, t);
            smoothTarget = Vector3.Lerp(smoothTarget, lookTarget, t);

            foreach (var cam in cams)
            {
                if (cam == null) continue;
                cam.transform.position = smoothPos;
                cam.transform.LookAt(smoothTarget);
            }

            if (Time.time - lastLog > 5f)
            {
                lastLog = Time.time;
                Plugin.LogSrc.LogInfo($"tp yaw={yawDeg:F1} target=({target.x:F1},{target.y:F1},{target.z:F1}) cam=({smoothPos.x:F1},{smoothPos.y:F1},{smoothPos.z:F1}) cams={cams.Count} dist={distance} h={height} pitch={pitch}");
            }
        }
        catch (Exception e)
        {
            Plugin.LogSrc.LogError("Orbit erro: " + e.Message);
        }
    }


    private float ReadYawDegrees()
    {
        try
        {
            string[] paths = new string[] {
                @"Z:\home\pc\.wine\drive_c\Project Jade\Game\game-065b32f80e924925a27b0933db75252f\v0.51\jade_mouse_yaw.bin",
                @"C:\Project Jade\Game\game-065b32f80e924925a27b0933db75252f\v0.51\jade_mouse_yaw.bin",
                "/home/pc/.wine/drive_c/Project Jade/Game/game-065b32f80e924925a27b0933db75252f/v0.51/jade_mouse_yaw.bin"
            };
            foreach (var p in paths)
            {
                if (string.IsNullOrEmpty(p) || !File.Exists(p)) continue;
                var bytes = File.ReadAllBytes(p);
                if (bytes.Length < 8) continue;
                float s = BitConverter.ToSingle(bytes, 0);
                float c = BitConverter.ToSingle(bytes, 4);
                if (!float.IsFinite(s) || !float.IsFinite(c)) continue;
                return (float)(2.0 * Math.Atan2(s, c) * 180.0 / Math.PI);
            }
        }
        catch { }
        return 0f;
    }

    private Transform FindPlayer()
    {
        try
        {
            var go = GameObject.FindGameObjectWithTag("Player");
            if (go != null) return go.transform;
        }
        catch { }

        try
        {
            Vector3 botPos;
            bool hasBot = TryReadBotState(out botPos);
            var all = GameObject.FindObjectsOfType<GameObject>();
            Transform best = null;
            float bestDist = 999999f;
            foreach (var go in all)
            {
                if (go == null) continue;
                var n = go.name;
                if (string.IsNullOrEmpty(n)) continue;
                bool nameMatch = n.Equals("LocalPlayer", StringComparison.OrdinalIgnoreCase) ||
                                 n.IndexOf("LocalPlayer", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                 n.Equals("Player", StringComparison.OrdinalIgnoreCase) ||
                                 n.StartsWith("Player(", StringComparison.OrdinalIgnoreCase) ||
                                 n.IndexOf("PlayerEntity", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                 n.IndexOf("LocalCharacter", StringComparison.OrdinalIgnoreCase) >= 0;
                // ignora UI/nomes de outros players
                if (n.IndexOf("Name", StringComparison.OrdinalIgnoreCase) >= 0) nameMatch = false;
                if (n.IndexOf("Count", StringComparison.OrdinalIgnoreCase) >= 0) nameMatch = false;
                if (n.IndexOf("Ungraded", StringComparison.OrdinalIgnoreCase) >= 0) nameMatch = false;
                if (!nameMatch) continue;
                if (go.GetComponent<Camera>() != null) continue;
                if (!hasBot) return go.transform;
                float d = Vector3.Distance(go.transform.position, botPos);
                if (d < bestDist) { bestDist = d; best = go.transform; }
            }
            if (best != null && bestDist < 50f) {
                return best;
            }
        }
        catch { }
        return null;
    }

    private bool TryReadBotState(out Vector3 pos)
    {
        pos = Vector3.zero;
        try
        {
            string[] paths = new string[] {
                @"Z:\tmp\jade-bot-state.txt",
                @"C:\jade-bot-state.txt",
                "/tmp/jade-bot-state.txt",
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".jade-bot", "bot_state.txt")
            };
            foreach (var p in paths)
            {
                if (string.IsNullOrEmpty(p) || !File.Exists(p)) continue;
                var line = File.ReadAllText(p);
                float px, py, pz;
                if (TryGetFloat(line, "px=", out px) && TryGetFloat(line, " py=", out py) && TryGetFloat(line, " pz=", out pz))
                {
                    if (float.IsFinite(px) && float.IsFinite(py) && float.IsFinite(pz))
                    {
                        pos = new Vector3(px, py, pz);
                        return true;
                    }
                }
            }
        }
        catch { }
        return false;
    }

    private bool TryGetFloat(string line, string key, out float v)
    {
        v = 0f;
        int i = line.IndexOf(key, StringComparison.Ordinal);
        if (i < 0) return false;
        i += key.Length;
        int end = i;
        while (end < line.Length && (char.IsDigit(line[end]) || line[end] == '.' || line[end] == '-' || line[end] == '+' || line[end] == 'e' || line[end] == 'E')) end++;
        var s = line.Substring(i, end - i);
        return float.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out v);
    }
}
