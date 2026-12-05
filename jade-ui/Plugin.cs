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

public class UIBehaviourFix : MonoBehaviour
{
    private float nextScan = 0f;
    private HashSet<int> seen = new HashSet<int>();

    private static string N(string s) => (s ?? "").ToLowerInvariant();
    private static bool IsWorld(Canvas c) => c != null && c.renderMode == RenderMode.WorldSpace;

    private static bool NameHas(string ln, params string[] parts)
    {
        foreach (var p in parts) if (ln.Contains(p)) return true;
        return false;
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
                    if (go.activeSelf) { go.SetActive(false); Plugin.LogSrc.LogInfo("Ocultado overhead HP: " + name + " root=" + rootName); }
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
                            rtMap.anchoredPosition = new Vector2(-20f, -20f);
                        }
                    }
                }

                // 3) HUD health/focus para canto superior esquerdo
                bool isHealth = NameHas(ln, "health", "vida") || ln == "hp" || (ln.Contains("life") && ln.Contains("bar"));
                bool isFocus  = NameHas(ln, "focus", "foco", "mana", "stamina", "energy") || ln == "mp";
                if (!isHealth && !isFocus) continue;
                if (world) continue;
                if (rootName.Contains("nameplate") || rootName.Contains("overhead")) continue;
                if (NameHas(ln, "enemy", "target", "monster", "mob", "other", "pet")) continue;
                // evita sub-elementos pequenos (fill/bg) - preferir container/bar
                bool container = ln.EndsWith("bar") || ln.EndsWith("health") || ln.EndsWith("focus") || ln.EndsWith("mana") || ln.EndsWith("stamina") || ln.Contains("bar") || ln.Contains("slider") || ln.Contains("panel") || ln.Contains("group") || ln.Contains("container");
                if (!container) continue;

                var rt = go.GetComponent<RectTransform>();
                if (rt == null || canvas == null) continue;

                rt.anchorMin = new Vector2(0f, 1f);
                rt.anchorMax = new Vector2(0f, 1f);
                rt.pivot = new Vector2(0f, 1f);
                float y = isHealth ? -20f : -52f;
                rt.anchoredPosition = new Vector2(20f, y);
            }
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Apply: " + e.Message); }
    }

    private void LateUpdate()
    {
        if (Time.time < nextScan) return;
        nextScan = Time.time + 3f;
        Scan();
        Apply();
    }
}
