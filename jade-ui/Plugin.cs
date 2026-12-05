using BepInEx;
using BepInEx.Unity.IL2CPP;
using BepInEx.Logging;
using UnityEngine;
using UnityEngine.UI;
using UnityEngine.InputSystem;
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
        Log.LogInfo("JadeUI carregado. F2 = modo editar/mover UI.");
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
    public float expX = 10f;
    public float expY = -100f;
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
    private string customPath = "";
    private bool editMode = false;
    private RectTransform dragging = null;
    private string draggingKind = "";
    private string draggingName = "";
    private Vector2 dragOffset;
    private Dictionary<string, Vector2> customPos = new Dictionary<string, Vector2>();

    class Target {
        public RectTransform rt; public string kind; public string name; public int id;
        public Vector2 origAnchorMin, origAnchorMax, origPivot, origAnchoredPos;
        public bool hasOrig;
    }
    private List<Target> targets = new List<Target>();
    private Dictionary<int, Target> known = new Dictionary<int, Target>();
    private bool applyEnabled = true;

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
        string pat = "\"" + key + "\"";
        int i = json.IndexOf(pat, StringComparison.OrdinalIgnoreCase);
        if (i < 0) return null;
        i = json.IndexOf(':', i);
        if (i < 0) return null;
        i++;
        while (i < json.Length && char.IsWhiteSpace(json[i])) i++;
        if (i >= json.Length) return null;
        int j = i;
        if (json[i] == '"') { j = i + 1; while (j < json.Length && json[j] != '"') j++; return json.Substring(i+1, j - (i+1)); }
        while (j < json.Length && json[j] != ',' && json[j] != '}' && json[j] != '\n' && json[j] != '\r') j++;
        return json.Substring(i, j - i).Trim();
    }

    private void EnsureConfigPath()
    {
        if (!string.IsNullOrEmpty(configPath)) return;
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string cfgDir = System.IO.Path.Combine(baseDir, "BepInEx", "config");
        System.IO.Directory.CreateDirectory(cfgDir);
        configPath = System.IO.Path.Combine(cfgDir, "JadeUI.json");
        customPath = System.IO.Path.Combine(cfgDir, "JadeUI.custom.txt");
    }

    private void LoadCustom()
    {
        try
        {
            EnsureConfigPath();
            if (!System.IO.File.Exists(customPath)) return;
            foreach (var line in System.IO.File.ReadAllLines(customPath))
            {
                if (string.IsNullOrWhiteSpace(line)) continue;
                var parts = line.Split('|');
                if (parts.Length < 3) continue;
                string name = parts[0];
                float x = ParseFloat(parts[1], 0f);
                float y = ParseFloat(parts[2], 0f);
                if (!string.IsNullOrEmpty(name)) customPos[name] = new Vector2(x, y);
            }
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("LoadCustom: " + e.Message); }
    }

    private void SaveCustom()
    {
        try
        {
            EnsureConfigPath();
            var lines = new List<string>();
            foreach (var kv in customPos)
                lines.Add(kv.Key + "|" + kv.Value.x.ToString(System.Globalization.CultureInfo.InvariantCulture) + "|" + kv.Value.y.ToString(System.Globalization.CultureInfo.InvariantCulture));
            System.IO.File.WriteAllLines(customPath, lines.ToArray());
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("SaveCustom: " + e.Message); }
    }

    private void EnsureConfig()
    {
        try
        {
            EnsureConfigPath();
            string def = System.IO.Path.Combine(System.IO.Path.GetDirectoryName(configPath), "JadeUI.default");
            if (System.IO.File.Exists(def)) { applyEnabled = false; return; }
            if (!System.IO.File.Exists(configPath))
            {
                if (!applyEnabled) return; // resetado para padrão do jogo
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
            v = GetJsonValue(json, "expX"); if (v != null) cfg.expX = ParseFloat(v, cfg.expX);
            v = GetJsonValue(json, "expY"); if (v != null) cfg.expY = ParseFloat(v, cfg.expY);
            v = GetJsonValue(json, "mapX"); if (v != null) cfg.mapX = ParseFloat(v, cfg.mapX);
            v = GetJsonValue(json, "mapY"); if (v != null) cfg.mapY = ParseFloat(v, cfg.mapY);
            v = GetJsonValue(json, "hideOverheadHealth"); if (v != null) cfg.hideOverheadHealth = ParseBool(v, cfg.hideOverheadHealth);
            LoadCustom();
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Config: " + e.Message); }
    }

    private void SaveConfig()
    {
        try
        {
            if (string.IsNullOrEmpty(configPath)) EnsureConfig();
            string json = "{\n" +
                "  \"healthX\": " + cfg.healthX.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"healthY\": " + cfg.healthY.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"focusX\": " + cfg.focusX.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"focusY\": " + cfg.focusY.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"buffX\": " + cfg.buffX.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"buffY\": " + cfg.buffY.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"expX\": " + cfg.expX.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"expY\": " + cfg.expY.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"mapX\": " + cfg.mapX.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"mapY\": " + cfg.mapY.ToString(System.Globalization.CultureInfo.InvariantCulture) + ",\n" +
                "  \"hideOverheadHealth\": " + (cfg.hideOverheadHealth ? "true" : "false") + "\n" +
                "}\n";
            System.IO.File.WriteAllText(configPath, json);
            SaveCustom();
            try { string def = System.IO.Path.Combine(System.IO.Path.GetDirectoryName(configPath), "JadeUI.default"); if (System.IO.File.Exists(def)) System.IO.File.Delete(def); } catch { }
            Plugin.LogSrc.LogInfo("Config salva: " + configPath);
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("SaveConfig: " + e.Message); }
    }

    private void Scan()
    {
        try
        {
            var all = GameObject.FindObjectsOfType<GameObject>();
            int n = 0;
            var newTargets = new List<Target>();
            foreach (var go in all)
            {
                if (go == null) continue;
                var name = go.name ?? "";
                var ln = N(name);

                var canvas = go.GetComponentInParent<Canvas>();
                bool world = IsWorld(canvas);
                var rootName = N(go.transform.root != null ? go.transform.root.name : "");

                // esconde overhead hp (uma vez por scan)
                bool overheadHp = (NameHas(ln, "health", "hp", "life", "vida"))
                    && (NameHas(ln, "bar", "fill", "slider", "bg", "background", "frame") || NameHas(ln, "nameplate", "overhead"));
                if (!overheadHp && NameHas(ln, "nameplate", "overhead") && NameHas(ln, "health", "hp", "life", "vida"))
                    overheadHp = true;
                if (!overheadHp && NameHas(ln, "health", "hp", "life", "vida") && world) overheadHp = true;
                if (overheadHp && (world || rootName.Contains("nameplate") || rootName.Contains("overhead") || NameHas(ln, "nameplate", "overhead")))
                {
                    if (cfg.hideOverheadHealth && go.activeSelf) { go.SetActive(false); Plugin.LogSrc.LogInfo("Ocultado overhead HP: " + name + " root=" + rootName); }
                    continue;
                }

                string kind = KindFor(ln, world, rootName);
                if (kind == null) continue;
                var rt = go.GetComponent<RectTransform>();
                if (rt == null || canvas == null) continue;
                if (kind == "generic" && !customPos.ContainsKey(name)) continue;

                Target t;
                if (known.ContainsKey(id)) {
                    t = known[id];
                    t.rt = rt; t.kind = kind; t.name = name;
                } else {
                    t = new Target { rt = rt, kind = kind, name = name, id = id,
                        origAnchorMin = rt.anchorMin, origAnchorMax = rt.anchorMax,
                        origPivot = rt.pivot, origAnchoredPos = rt.anchoredPosition, hasOrig = true };
                    known[id] = t;
                }
                newTargets.Add(t);

                int id = go.GetInstanceID();
                if (seen.Contains(id)) continue;
                seen.Add(id);
                string extra = $" anchorMin={rt.anchorMin} anchorMax={rt.anchorMax} anchored={rt.anchoredPosition} size={rt.sizeDelta} pivot={rt.pivot}";
                string cinfo = canvas != null ? $" canvas={canvas.name} render={canvas.renderMode}" : " canvas=(none)";
                Plugin.LogSrc.LogInfo($"UI-CAND name={name} root={(go.transform.root!=null?go.transform.root.name:"(null)")} parent={(go.transform.parent!=null?go.transform.parent.name:"(null)")} active={go.activeInHierarchy}{extra}{cinfo}");
                n++; if (n > 200) break;
            }
            targets = newTargets;
            if (n > 0) Plugin.LogSrc.LogInfo("UI-CAND novos=" + n);
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Scan: " + e.Message); }
    }

    private string KindFor(string ln, bool world, string rootName)
    {
        if (world) return null;
        if (rootName.Contains("nameplate") || rootName.Contains("overhead")) return null;
        if (NameHas(ln, "enemy", "target", "monster", "mob", "other", "pet")) return null;

        bool isHealth = NameHas(ln, "health", "vida") || ln == "hp" || (ln.Contains("life") && ln.Contains("bar"));
        bool isFocus  = NameHas(ln, "focus", "foco", "mana", "stamina", "energy") || ln == "mp";
        bool isBuff   = NameHas(ln, "buff", "debuff", "status", "effect", "aura", "cooldown");
        bool isBigMap = ln.Contains("map") && !ln.Contains("mini");
        bool isExp    = NameHas(ln, "exp", "xp", "experience", "experiencia");
        bool isMenu   = NameHas(ln, "menu", "button", "btn", "hudmenu", "settings", "bag", "inventory", "skillbutton");
        bool isPotion = NameHas(ln, "potion", "pocao", "poção", "consumable", "quickslot", "quick slot", "hotbar", "hot bar", "itemslot", "slot");
        bool isAttack = NameHas(ln, "attack", "atack", "ataque", "combat", "skill");

        if (isBigMap)
        {
            bool panel = ln == "map" || ln.Contains("map panel") || ln.Contains("mappanel") || ln.Contains("bigmap") || ln.Contains("worldmap") || ln.Contains("world map") || ln.Contains("mapwindow") || ln.Contains("map window") || ln.Contains("mapcontainer") || ln.Contains("map container") || ln.Contains("fullmap") || ln.EndsWith("map");
            return panel ? "map" : null;
        }
        if (isHealth)
        {
            bool container = ln.EndsWith("bar") || ln.EndsWith("health") || ln.Contains("bar") || ln.Contains("slider") || ln.Contains("panel") || ln.Contains("group") || ln.Contains("container");
            return container ? "health" : null;
        }
        if (isFocus)
        {
            bool container = ln.EndsWith("bar") || ln.EndsWith("focus") || ln.EndsWith("mana") || ln.EndsWith("stamina") || ln.Contains("bar") || ln.Contains("slider") || ln.Contains("panel") || ln.Contains("group") || ln.Contains("container");
            return container ? "focus" : null;
        }
        if (isExp)
        {
            bool container = NameHas(ln, "bar", "slider", "panel", "group", "container", "bg", "background") || ln.EndsWith("exp") || ln.EndsWith("xp");
            return container ? "exp" : null;
        }
        if (isBuff)
        {
            bool container = NameHas(ln, "container", "panel", "group", "list", "grid", "bar", "holder", "area") || ln.EndsWith("buffs") || ln.EndsWith("debuffs") || ln.EndsWith("status") || ln.EndsWith("effects");
            return container ? "buff" : null;
        }
        // elementos genéricos movíveis no modo edição (menu/botoes/pocao/ataque/hotbar)
        if (isPotion || isAttack || isMenu)
        {
            // evita textos/labels pequenos demais? deixamos container-like
            return "generic";
        }
        return null;
    }

    private Vector2 PosFor(string kind, string name)
    {
        if (kind == "health") return new Vector2(cfg.healthX, cfg.healthY);
        if (kind == "focus") return new Vector2(cfg.focusX, cfg.focusY);
        if (kind == "buff") return new Vector2(cfg.buffX, cfg.buffY);
        if (kind == "exp") return new Vector2(cfg.expX, cfg.expY);
        if (kind == "map") return new Vector2(cfg.mapX, cfg.mapY);
        if (kind == "generic" && !string.IsNullOrEmpty(name) && customPos.ContainsKey(name)) return customPos[name];
        return new Vector2(float.NaN, float.NaN);
    }

    private void SetPosFor(string kind, string name, Vector2 p)
    {
        if (kind == "health") { cfg.healthX = p.x; cfg.healthY = p.y; }
        else if (kind == "focus") { cfg.focusX = p.x; cfg.focusY = p.y; }
        else if (kind == "buff") { cfg.buffX = p.x; cfg.buffY = p.y; }
        else if (kind == "exp") { cfg.expX = p.x; cfg.expY = p.y; }
        else if (kind == "map") { cfg.mapX = p.x; cfg.mapY = p.y; }
        else if (kind == "generic" && !string.IsNullOrEmpty(name)) { customPos[name] = p; }
    }

    private void Apply()
    {
        try
        {
            if (!applyEnabled) return;
            for (int i = 0; i < targets.Count; i++)
            {
                var t = targets[i];
                if (t == null || t.rt == null) continue;
                if (editMode && dragging == t.rt) continue;

                if (t.kind == "map")
                {
                    t.rt.anchorMin = new Vector2(1f, 1f);
                    t.rt.anchorMax = new Vector2(1f, 1f);
                    t.rt.pivot = new Vector2(1f, 1f);
                }
                else
                {
                    t.rt.anchorMin = new Vector2(0f, 1f);
                    t.rt.anchorMax = new Vector2(0f, 1f);
                    t.rt.pivot = new Vector2(0f, 1f);
                }

                Vector2 p = PosFor(t.kind, t.name);
                if (!float.IsNaN(p.x)) t.rt.anchoredPosition = p;
            }
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Apply: " + e.Message); }
    }

    private bool prevF2 = false;
    private float nextEditCheck = 0f;

    private bool F2Pressed()
    {
        try {
            var kb = Keyboard.current;
            if (kb != null)
            {
                bool down = kb.f2Key.isPressed;
                bool pressed = down && !prevF2;
                prevF2 = down;
                if (pressed) return true;
            }
        } catch { }
        return false;
    }

    private void ResetToDefault()
    {
        // restaura posições originais capturadas
        try {
            foreach (var kv in known)
            {
                var t = kv.Value;
                if (t == null || t.rt == null || !t.hasOrig) continue;
                t.rt.anchorMin = t.origAnchorMin;
                t.rt.anchorMax = t.origAnchorMax;
                t.rt.pivot = t.origPivot;
                t.rt.anchoredPosition = t.origAnchoredPos;
            }
        } catch { }

        cfg = new UIConfig();
        customPos.Clear();
        applyEnabled = false; // volta ao padrão do jogo (sem forçar layout)
        try {
            EnsureConfigPath();
            if (System.IO.File.Exists(configPath)) System.IO.File.Delete(configPath);
            if (!string.IsNullOrEmpty(customPath) && System.IO.File.Exists(customPath)) System.IO.File.Delete(customPath);
            string flag = System.IO.Path.Combine(System.IO.Path.GetDirectoryName(configPath), "JadeUI.editmode");
            if (System.IO.File.Exists(flag)) System.IO.File.Delete(flag);
            string def = System.IO.Path.Combine(System.IO.Path.GetDirectoryName(configPath), "JadeUI.default");
            System.IO.File.WriteAllText(def, "default");
        } catch { }
        editMode = false;
        Plugin.LogSrc.LogInfo("UI resetada para padrão do jogo.");
    }

    private void CheckEditToggleFile()
    {
        try {
            EnsureConfigPath();
            string flag = System.IO.Path.Combine(System.IO.Path.GetDirectoryName(configPath), "JadeUI.editmode");
            bool want = System.IO.File.Exists(flag);
            if (want != editMode)
            {
                editMode = want;
                dragging = null; draggingKind = ""; draggingName = "";
                if (!editMode) { SaveConfig(); Plugin.LogSrc.LogInfo("Modo edição UI: OFF (posições salvas)"); }
                else { Plugin.LogSrc.LogInfo("Modo edição UI: ON (arraste com mouse, remova JadeUI.editmode para salvar)"); }
            }

            string resetFlag = System.IO.Path.Combine(System.IO.Path.GetDirectoryName(configPath), "JadeUI.reset");
            if (System.IO.File.Exists(resetFlag))
            {
                try { System.IO.File.Delete(resetFlag); } catch { }
                ResetToDefault();
            }
        } catch { }
    }

    private void HandleEditMode()
    {
        try
        {
            if (Time.time >= nextEditCheck)
            {
                nextEditCheck = Time.time + 0.5f;
                CheckEditToggleFile();
            }

            var ms = Mouse.current;
            if (F2Pressed())
            {
                editMode = !editMode;
                dragging = null;
                draggingKind = "";
                draggingName = "";
                // sincroniza arquivo flag
                try {
                    EnsureConfigPath();
                    string flag = System.IO.Path.Combine(System.IO.Path.GetDirectoryName(configPath), "JadeUI.editmode");
                    if (editMode) System.IO.File.WriteAllText(flag, "on");
                    else if (System.IO.File.Exists(flag)) System.IO.File.Delete(flag);
                } catch { }
                if (!editMode)
                {
                    applyEnabled = true;
                    SaveConfig();
                    Plugin.LogSrc.LogInfo("Modo edição UI: OFF (posições salvas)");
                }
                else
                {
                    Plugin.LogSrc.LogInfo("Modo edição UI: ON (arraste com mouse, F2 para salvar)");
                }
            }

            // F4 = resetar para padrão
            try {
                var kb = Keyboard.current;
                if (kb != null && kb.f4Key.wasPressedThisFrame) ResetToDefault();
            } catch { }

            if (!editMode) return;
            if (ms == null) return;

            Vector2 mouse = ms.position.ReadValue();
            if (ms.leftButton.wasPressedThisFrame)
            {
                // coleta hits e escolhe o melhor CONTAINER (não pedaço solto, não painel gigante)
                var all = GameObject.FindObjectsOfType<GameObject>();
                RectTransform bestRt = null;
                string bestKind = null;
                string bestName = null;
                float bestScore = float.MaxValue;
                int bestDepth = -1;
                int hits = 0;
                foreach (var go in all)
                {
                    if (go == null) continue;
                    var rt = go.GetComponent<RectTransform>();
                    if (rt == null) continue;
                    var canvas = go.GetComponentInParent<Canvas>();
                    if (canvas == null || IsWorld(canvas)) continue;
                    Camera cam = canvas.renderMode == RenderMode.ScreenSpaceOverlay ? null : canvas.worldCamera;
                    if (!RectTransformUtility.RectangleContainsScreenPoint(rt, mouse, cam)) continue;
                    hits++;

                    string nm = go.name ?? "";
                    string ln = N(nm);
                    string kind = KindFor(ln, false, N(go.transform.root != null ? go.transform.root.name : ""));

                    bool isInternal = ln.Contains("fill") || ln.Contains("background") || ln.Contains("bg") || ln.Contains("shadow") || ln.Contains("text") || ln.Contains("value") || ln.Contains("label") || ln.Contains("icon") || ln.Contains("image") || ln.Contains("img") || ln.Contains("amount") || ln.Contains("number") || ln.Contains("title") || ln.Contains("name");

                    // sobe para achar container nomeado/tipo conhecido (evita mover só sombra/texto/fill)
                    RectTransform chosen = rt;
                    string chosenKind = kind;
                    string chosenName = nm;
                    var walk = rt;
                    int up = 0;
                    while (walk != null && up < 8)
                    {
                        string wname = walk.gameObject.name ?? "";
                        string wln = N(wname);
                        string wk = KindFor(wln, false, N(walk.root != null ? walk.root.name : ""));
                        bool tooBigName = wln == "bottom bar" || wln == "windows" || wln == "hud" || wln == "canvas" || wln.Contains("screen") || wln.Contains("root");
                        if (wk != null && wk != "generic")
                        {
                            chosen = walk; chosenKind = wk; chosenName = wname; break;
                        }
                        bool wInternal = wln.Contains("fill") || wln.Contains("background") || wln.Contains("bg") || wln.Contains("shadow") || wln.Contains("text") || wln.Contains("value") || wln.Contains("label") || wln.Contains("icon") || wln.Contains("image") || wln.Contains("img") || wln.Contains("amount") || wln.Contains("number") || wln.Contains("title") || wln.Contains("name");
                        bool looksContainer = wln.Contains("button") || wln.Contains("btn") || wln.Contains("slot") || wln.Contains("item") || wln.Contains("potion") || wln.Contains("attack") || wln.Contains("skill") || wln.Contains("menu") || wln.Contains("hotkey") || wln.Contains("action") || wln.Contains("ability") || wln.Contains("container") || wln.Contains("group") || wln.Contains("panel") || wln.Contains("holder");
                        if (wInternal)
                        {
                            walk = walk.parent as RectTransform; up++; continue;
                        }
                        if (looksContainer && !tooBigName)
                        {
                            chosen = walk; chosenKind = wk ?? "generic"; chosenName = wname; break;
                        }
                        walk = walk.parent as RectTransform;
                        up++;
                    }
                    if (chosenKind == null) chosenKind = "generic";

                    if (isInternal && chosen == rt)
                    {
                        var p = rt.parent as RectTransform;
                        if (p != null) { chosen = p; chosenName = p.gameObject.name ?? nm; chosenKind = KindFor(N(chosenName), false, N(p.root != null ? p.root.name : "")) ?? "generic"; }
                    }

                    // evita pegar containers enormes (painel inteiro / bottom bar / windows)
                    float chosenArea = Mathf.Abs(chosen.rect.width * chosen.rect.height);
                    string cLn = N(chosenName);
                    bool huge = chosenArea > 250000f || cLn == "bottom bar" || cLn == "windows" || cLn == "hud" || cLn == "canvas" || cLn.Contains("screen");
                    if (huge)
                    {
                        // tenta achar um filho/ancestral intermediário menor sob o mouse
                        RectTransform smaller = null; string smallerName = null; string smallerKind = null; float smallerArea = float.MaxValue;
                        foreach (var go2 in all)
                        {
                            if (go2 == null) continue;
                            var rt2 = go2.GetComponent<RectTransform>();
                            if (rt2 == null) continue;
                            var cv2 = go2.GetComponentInParent<Canvas>();
                            if (cv2 == null || IsWorld(cv2)) continue;
                            Camera cam2 = cv2.renderMode == RenderMode.ScreenSpaceOverlay ? null : cv2.worldCamera;
                            if (!RectTransformUtility.RectangleContainsScreenPoint(rt2, mouse, cam2)) continue;
                            if (!rt2.IsChildOf(chosen)) continue;
                            float a2 = Mathf.Abs(rt2.rect.width * rt2.rect.height);
                            if (a2 <= 0 || a2 > 120000f) continue;
                            string n2 = go2.name ?? "";
                            string ln2 = N(n2);
                            bool bad2 = ln2.Contains("text") || ln2.Contains("label") || ln2.Contains("fill") || ln2.Contains("background") || ln2.Contains("shadow");
                            if (bad2) continue;
                            int d2 = 0; var tt2 = rt2.transform; while (tt2 != null) { d2++; tt2 = tt2.parent; }
                            // pega o mais profundo dentro do range aceitável
                            if (smaller == null || d2 > 0)
                            {
                                if (smaller == null || a2 < smallerArea) { smaller = rt2; smallerName = n2; smallerKind = KindFor(ln2, false, N(rt2.root!=null?rt2.root.name:"")) ?? "generic"; smallerArea = a2; }
                            }
                        }
                        if (smaller != null) { chosen = smaller; chosenName = smallerName; chosenKind = smallerKind; chosenArea = smallerArea; }
                    }

                    float area = Mathf.Abs(chosen.rect.width * chosen.rect.height);
                    if (area <= 0) area = 999999f;
                    int depth = 0; var tt = chosen.transform; while (tt != null) { depth++; tt = tt.parent; }
                    // score: prefere kind conhecido; depois containers de tamanho médio; evita muito grande
                    float score = area;
                    if (chosenKind == "generic") score += 50000f;
                    if (area > 600000f) score += area; // penaliza painéis enormes
                    if (internalPiece && chosen == rt) score += 100000f;

                    if (bestRt == null || score < bestScore || (Math.Abs(score - bestScore) < 1f && depth > bestDepth))
                    {
                        bestRt = chosen; bestKind = chosenKind; bestName = chosenName; bestScore = score; bestDepth = depth;
                    }
                }
                Plugin.LogSrc.LogInfo("Edit click mouse=" + mouse.x + "," + mouse.y + " hits=" + hits);
                if (bestRt != null)
                {
                    var parentRt = bestRt.parent as RectTransform;
                    if (parentRt != null)
                    {
                        var canvas = bestRt.GetComponentInParent<Canvas>();
                        Camera cam = (canvas != null && canvas.renderMode == RenderMode.ScreenSpaceOverlay) ? null : (canvas != null ? canvas.worldCamera : null);
                        dragging = bestRt;
                        draggingKind = bestKind;
                        draggingName = bestName;
                        if (RectTransformUtility.ScreenPointToLocalPointInRectangle(parentRt, mouse, cam, out var local))
                            dragOffset = bestRt.anchoredPosition - local;
                        else
                            dragOffset = Vector2.zero;
                        Plugin.LogSrc.LogInfo("Drag start: " + bestName + " kind=" + bestKind + " score=" + bestScore);
                    }
                }
            }

            if (dragging != null && ms.leftButton.isPressed)
            {
                var parent = dragging.parent as RectTransform;
                if (parent == null) { dragging = null; draggingKind = ""; draggingName = ""; }
                else
                {
                    var canvas = dragging.GetComponentInParent<Canvas>();
                    Camera cam = (canvas != null && canvas.renderMode == RenderMode.ScreenSpaceOverlay) ? null : (canvas != null ? canvas.worldCamera : null);
                    if (RectTransformUtility.ScreenPointToLocalPointInRectangle(parent, mouse, cam, out var local))
                    {
                        Vector2 newPos = local + dragOffset;
                        dragging.anchoredPosition = newPos;
                        SetPosFor(draggingKind, draggingName, newPos);
                    }
                }
            }

            if (ms.leftButton.wasReleasedThisFrame)
            {
                if (dragging != null) { applyEnabled = true; SaveConfig(); }
                dragging = null;
                draggingKind = "";
                draggingName = "";
            }
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("EditMode: " + e.Message); }
    }

    private void LateUpdate()
    {
        if (Time.time >= nextConfigReload)
        {
            nextConfigReload = Time.time + 2f;
            // em modo edição não recarrega do arquivo para não sobrescrever arraste
            if (!editMode) EnsureConfig();
            else EnsureConfigPathOnly();
        }

        if (Time.time >= nextScan)
        {
            nextScan = Time.time + 3f;
            Scan();
        }
        Apply();
        HandleEditMode();
    }

    private void EnsureConfigPathOnly()
    {
        if (!string.IsNullOrEmpty(configPath)) return;
        try {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string cfgDir = System.IO.Path.Combine(baseDir, "BepInEx", "config");
            System.IO.Directory.CreateDirectory(cfgDir);
            configPath = System.IO.Path.Combine(cfgDir, "JadeUI.json");
        } catch { }
    }
}
