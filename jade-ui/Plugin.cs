using BepInEx;
using BepInEx.Unity.IL2CPP;
using BepInEx.Logging;
using UnityEngine;
using UnityEngine.UI;
using Il2CppInterop.Runtime.Injection;
using System;
using System.Collections.Generic;

namespace JadeUI;

[BepInPlugin("jade.ui", "JadeUI", "1.0.0")]
public class Plugin : BasePlugin
{
    internal static ManualLogSource LogSrc;
    public override void Load()
    {
        LogSrc = Log;
        ClassInjector.RegisterTypeInIl2Cpp<UIBehaviourFix>();
        var go = new GameObject("JadeUI");
        GameObject.DontDestroyOnLoad(go);
        go.hideFlags = HideFlags.HideAndDontSave;
        go.AddComponent<UIBehaviourFix>();
        Log.LogInfo("JadeUI carregado.");
    }
}

public class UIConfig
{
    public float healthX = 10f;
    public float healthY = -10f;
    public float focusX = 10f;
    public float focusY = -38f;
    public float buffX = 10f;
    public float buffY = -70f;
    public float mapX = -20f;
    public float mapY = -20f;
    public bool hideOverheadHealth = true;
}

public class UIBehaviourFix : MonoBehaviour
{
    private float nextScan = 0f;
    private HashSet<int> seen = new HashSet<int>();
    private UIConfig cfg = new UIConfig();
    private float nextConfigReload = 0f;
    private string configPath = "";

    private static string N(string s) => (s ?? "").ToLowerInvariant();
    private static bool IsWorld(Canvas c) => c != null && c.renderMode == RenderMode.WorldSpace;

    private static bool NameHas(string ln, params string[] parts)
    {
        foreach (var p in parts) if (ln.Contains(p)) return true;
        return false;
    }

    private static float ParseFloat(string s, float defVal)
    {
        try { return float.Parse(s.Trim(), System.Globalization.CultureInfo.InvariantCulture); }
        catch { return defVal; }
    }
    private static bool ParseBool(string s, bool defVal)
    {
        s = (s ?? "").Trim().ToLowerInvariant();
        if (s == "true" || s == "1" || s == "yes") return true;
        if (s == "false" || s == "0" || s == "no") return false;
        return defVal;
    }
    private static string GetJsonValue(string json, string key)
    {
        // parser simples para "key": value
        string pat = "\"" + key + "\"";
        int i = json.IndexOf(pat, StringComparison.OrdinalIgnoreCase);
        if (i < 0) return null;
        i = json.IndexOf(':', i);
        if (i < 0) return null;
        i++;
        while (i < json.Length && char.IsWhiteSpace(json[i])) i++;
        if (i >= json.Length) return null;
        int j = i;
        bool inStr = false;
        if (json[i] == '"') { inStr = true; j = i + 1; while (j < json.Length && json[j] != '"') j++; return json.Substring(i+1, j - (i+1)); }
        while (j < json.Length && json[j] != ',' && json[j] != '}' && json[j] != '\n' && json[j] != '\r') j++;
        return json.Substring(i, j - i).Trim();
    }

    private void EnsureConfig()
    {
        try
        {
            if (string.IsNullOrEmpty(configPath))
            {
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                string cfgDir = System.IO.Path.Combine(baseDir, "BepInEx", "config");
                System.IO.Directory.CreateDirectory(cfgDir);
                configPath = System.IO.Path.Combine(cfgDir, "JadeUI.json");
            }
            if (!System.IO.File.Exists(configPath))
            {
                SaveConfig();
                Plugin.LogSrc.LogInfo("Config criada: " + configPath);
                return;
            }
            string json = System.IO.File.ReadAllText(configPath);
            var v = GetJsonValue(json, "healthX"); if (v != null) cfg.healthX = ParseFloat(v, cfg.healthX);
            v = GetJsonValue(json, "healthY"); if (v != null) cfg.healthY = ParseFloat(v, cfg.healthY);
            v = GetJsonValue(json, "focusX"); if (v != null) cfg.focusX = ParseFloat(v, cfg.focusX);
            v = GetJsonValue(json, "focusY"); if (v != null) cfg.focusY = ParseFloat(v, cfg.focusY);
            v = GetJsonValue(json, "buffX"); if (v != null) cfg.buffX = ParseFloat(v, cfg.buffX);
            v = GetJsonValue(json, "buffY"); if (v != null) cfg.buffY = ParseFloat(v, cfg.buffY);
            v = GetJsonValue(json, "mapX"); if (v != null) cfg.mapX = ParseFloat(v, cfg.mapX);
            v = GetJsonValue(json, "mapY"); if (v != null) cfg.mapY = ParseFloat(v, cfg.mapY);
            v = GetJsonValue(json, "hideOverheadHealth"); if (v != null) cfg.hideOverheadHealth = ParseBool(v, cfg.hideOverheadHealth);
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Config: " + e.Message); }
    }

    private void SaveConfig()
    {
        try
        {
            string json = "{\n" +
                "  \"healthX\": " + cfg.healthX.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"healthY\": " + cfg.healthY.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"focusX\": " + cfg.focusX.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"focusY\": " + cfg.focusY.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"buffX\": " + cfg.buffX.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"buffY\": " + cfg.buffY.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"mapX\": " + cfg.mapX.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"mapY\": " + cfg.mapY.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"hideOverheadHealth\": " + (cfg.hideOverheadHealth ? "true" : "false") + "\n" +
                "}\n";
            System.IO.File.WriteAllText(configPath, json);
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("SaveConfig: " + e.Message); }
    }

    private void Scan()
    {
        try
        {
            var all = GameObject.FindObjectsOfType<GameObject>();
            int n = 0;
            foreach (var go in all)
            {
                if (go == null) continue;
                var name = go.name ?? "";
                var ln = N(name);
                bool hud = NameHas(ln, "health", "focus", "stamina", "mana", "energy", "vida", "foco", "hp", "mp");
                bool nameplate = NameHas(ln, "nameplate", "overhead");
                bool map = ln.Contains("map");
                if (!hud && !nameplate && !map) continue;
                int id = go.GetInstanceID();
                if (seen.Contains(id)) continue;
                seen.Add(id);

                var rt = go.GetComponent<RectTransform>();
                var pos = go.transform.position;
                string root = go.transform.root != null ? go.transform.root.name : "(null)";
                string parent = go.transform.parent != null ? go.transform.parent.name : "(null)";
                string extra = "";
                if (rt != null) extra = $" anchorMin={rt.anchorMin} anchorMax={rt.anchorMax} anchored={rt.anchoredPosition} size={rt.sizeDelta} pivot={rt.pivot}";
                var canvas = go.GetComponentInParent<Canvas>();
                string cinfo = canvas != null ? $" canvas={canvas.name} render={canvas.renderMode}" : " canvas=(none)";
                Plugin.LogSrc.LogInfo($"UI-CAND name={name} root={root} parent={parent} active={go.activeInHierarchy}{extra}{cinfo}");
                n++; if (n > 200) break;
            }
            if (n > 0) Plugin.LogSrc.LogInfo("UI-CAND novos=" + n);
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Scan: " + e.Message); }
    }

    private void Apply()
    {
        try
        {
            var all = GameObject.FindObjectsOfType<GameObject>();
            foreach (var go in all)
            {
                if (go == null) continue;
                var name = go.name ?? "";
                var ln = N(name);
                var canvas = go.GetComponentInParent<Canvas>();
                bool world = IsWorld(canvas);
                var rootName = N(go.transform.root != null ? go.transform.root.name : "");

                // 1) remover barra de vida em cima do player (world-space / nameplate)
                bool overheadHp = (NameHas(ln, "health", "hp", "life", "vida"))
                    && (NameHas(ln, "bar", "fill", "slider", "bg", "background", "frame") || NameHas(ln, "nameplate", "overhead"));
                if (!overheadHp && NameHas(ln, "nameplate", "overhead") && NameHas(ln, "health", "hp", "life", "vida"))
                    overheadHp = true;
                if (!overheadHp && NameHas(ln, "health", "hp", "life", "vida") && world) overheadHp = true;
                if (overheadHp && (world || rootName.Contains("nameplate") || rootName.Contains("overhead") || NameHas(ln, "nameplate", "overhead")))
                {
                    if (cfg.hideOverheadHealth)
                    {
                        if (go.activeSelf) { go.SetActive(false); Plugin.LogSrc.LogInfo("Ocultado overhead HP: " + name + " root=" + rootName); }
                    }
                    continue;
                }

                // 2) Mapa grande (M) para canto superior direito
                bool isBigMap = ln.Contains("map") && !ln.Contains("mini");
                if (isBigMap)
                {
                    var rtMap = go.GetComponent<RectTransform>();
                    if (rtMap != null && !world)
                    {
                        bool panel = ln == "map" || ln.Contains("map panel") || ln.Contains("mappanel") || ln.Contains("bigmap") || ln.Contains("worldmap") || ln.Contains("world map") || ln.Contains("mapwindow") || ln.Contains("map window") || ln.Contains("mapcontainer") || ln.Contains("map container") || ln.Contains("fullmap") || ln.EndsWith("map");
                        if (panel)
                        {
                            rtMap.anchorMin = new Vector2(1f, 1f);
                            rtMap.anchorMax = new Vector2(1f, 1f);
                            rtMap.pivot = new Vector2(1f, 1f);
                            rtMap.anchoredPosition = new Vector2(cfg.mapX, cfg.mapY);
                        }
                    }
                }

                // 3) HUD health/focus/buffs para canto superior esquerdo
                bool isHealth = NameHas(ln, "health", "vida") || ln == "hp" || (ln.Contains("life") && ln.Contains("bar"));
                bool isFocus  = NameHas(ln, "focus", "foco", "mana", "stamina", "energy") || ln == "mp";
                bool isBuff   = NameHas(ln, "buff", "debuff", "status", "effect", "aura", "cooldown");
                if (!isHealth && !isFocus && !isBuff) continue;
                if (world) continue;
                if (rootName.Contains("nameplate") || rootName.Contains("overhead")) continue;
                if (NameHas(ln, "enemy", "target", "monster", "mob", "other", "pet")) continue;

                bool container;
                if (isBuff)
                    container = NameHas(ln, "container", "panel", "group", "list", "grid", "bar", "holder", "area") || ln.EndsWith("buffs") || ln.EndsWith("debuffs") || ln.EndsWith("status") || ln.EndsWith("effects");
                else
                    container = ln.EndsWith("bar") || ln.EndsWith("health") || ln.EndsWith("focus") || ln.EndsWith("mana") || ln.EndsWith("stamina") || ln.Contains("bar") || ln.Contains("slider") || ln.Contains("panel") || ln.Contains("group") || ln.Contains("container");
                if (!container) continue;

                var rt = go.GetComponent<RectTransform>();
                if (rt == null || canvas == null) continue;

                rt.anchorMin = new Vector2(0f, 1f);
                rt.anchorMax = new Vector2(0f, 1f);
                rt.pivot = new Vector2(0f, 1f);
                float x = isHealth ? cfg.healthX : (isFocus ? cfg.focusX : cfg.buffX);
                float y = isHealth ? cfg.healthY : (isFocus ? cfg.focusY : cfg.buffY);
                rt.anchoredPosition = new Vector2(x, y);
            }
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Apply: " + e.Message); }
    }

    private void LateUpdate()
    {
        if (Time.time >= nextConfigReload)
        {
            nextConfigReload = Time.time + 2f;
            EnsureConfig();
        }
        if (Time.time < nextScan) return;
        nextScan = Time.time + 3f;
        Scan();
        Apply();
    }
}
