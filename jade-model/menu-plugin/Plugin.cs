using BepInEx;
using BepInEx.Unity.IL2CPP;
using BepInEx.Logging;
using UnityEngine;
using UnityEngine.InputSystem;
using Il2CppInterop.Runtime.Injection;
using System;
using System.Collections.Generic;
using System.IO;

namespace JadeModelMenu;

[BepInPlugin("jade.model.menu", "JadeModelMenu", "1.0.0")]
public class Plugin : BasePlugin
{
    internal static ManualLogSource LogSrc;
    public override void Load()
    {
        LogSrc = Log;
        ClassInjector.RegisterTypeInIl2Cpp<MenuBehaviour>();
        var go = new GameObject("JadeModelMenu");
        GameObject.DontDestroyOnLoad(go);
        go.hideFlags = HideFlags.HideAndDontSave;
        go.AddComponent<MenuBehaviour>();
        Log.LogInfo("JadeModelMenu carregado. F6 = abrir menu de modelos.");
    }
}

public class MenuBehaviour : MonoBehaviour
{
    private bool show = false;
    private Vector2 scroll;
    private string tab = "player"; // player, npc, mob
    private List<string> models = new List<string>();
    private Dictionary<string, List<string>> categories = new Dictionary<string, List<string>>();
    private string selectedPlayer = "cj";
    private string selectedNpc = "";
    private string selectedMob = "";
    private string status = "";
    private string configPath = "";
    private Rect winRect = new Rect(20, 20, 420, 520);

    private void Start()
    {
        LoadCatalog();
        LoadConfig();
    }

    private void LoadCatalog()
    {
        try
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string[] candidates = new string[] {
                Path.Combine(baseDir, "BepInEx", "plugins", "GtaWorld", "catalog.txt"),
                Path.Combine(baseDir, "BepInEx", "plugins", "GtaWorld", "catalog.json"),
                Path.Combine(baseDir, "BepInEx", "config", "JadeModel", "catalog.txt"),
            };
            string catPath = null;
            foreach (var c in candidates) { if (File.Exists(c)) { catPath = c; break; } }
            categories["player"] = new List<string>() { "cj" };
            categories["npc"] = new List<string>();
            categories["mob"] = new List<string>();
            if (catPath != null)
            {
                var text = File.ReadAllText(catPath).Trim();
                // formato: gang|a,b,c  npc|...  dummy|...
                foreach (var line in text.Split(new[] { '\n', '\r' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    var parts = line.Split('|');
                    if (parts.Length < 2) continue;
                    var key = parts[0].Trim().ToLowerInvariant();
                    var vals = parts[1].Split(new[] { ',', ' ' }, StringSplitOptions.RemoveEmptyEntries);
                    foreach (var v in vals)
                    {
                        var m = v.Trim();
                        if (m.Length == 0) continue;
                        if (key == "npc" || key == "dummy" || key == "neell") { if (!categories["npc"].Contains(m)) categories["npc"].Add(m); }
                        else { if (!categories["mob"].Contains(m)) categories["mob"].Add(m); } // gang e outros -> mob
                        if (!models.Contains(m)) models.Add(m);
                    }
                }
            }
            // fallback: scan .dat files
            string gw = Path.Combine(baseDir, "BepInEx", "plugins", "GtaWorld");
            if (Directory.Exists(gw))
            {
                foreach (var f in Directory.GetFiles(gw, "*.dat"))
                {
                    var m = Path.GetFileNameWithoutExtension(f);
                    if (!models.Contains(m)) models.Add(m);
                    if (!categories["mob"].Contains(m) && !categories["npc"].Contains(m)) categories["mob"].Add(m);
                }
            }
            models.Sort();
            categories["npc"].Sort();
            categories["mob"].Sort();
            if (!models.Contains("cj")) models.Insert(0, "cj");
            Plugin.LogSrc.LogInfo("Catalogo carregado. modelos=" + models.Count);
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Catalogo: " + e.Message); }
    }

    private string CfgDir()
    {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string dir = Path.Combine(baseDir, "BepInEx", "config");
        Directory.CreateDirectory(dir);
        return dir;
    }

    private void LoadConfig()
    {
        try
        {
            configPath = Path.Combine(CfgDir(), "JadeModel.json");
            if (!File.Exists(configPath)) { SaveConfig(); return; }
            var json = File.ReadAllText(configPath);
            selectedPlayer = GetJsonValue(json, "player") ?? selectedPlayer;
            selectedNpc = GetJsonValue(json, "npc") ?? selectedNpc;
            selectedMob = GetJsonValue(json, "mob") ?? selectedMob;
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("LoadConfig: " + e.Message); }
    }

    private void SaveConfig()
    {
        try
        {
            configPath = Path.Combine(CfgDir(), "JadeModel.json");
            string json = "{\n" +
                "  \"player\": \"" + Esc(selectedPlayer) + "\",\n" +
                "  \"npc\": \"" + Esc(selectedNpc) + "\",\n" +
                "  \"mob\": \"" + Esc(selectedMob) + "\"\n" +
                "}\n";
            File.WriteAllText(configPath, json);
            status = "Salvo: " + configPath;
            Plugin.LogSrc.LogInfo(status);
        }
        catch (Exception e) { status = "Erro ao salvar: " + e.Message; }
    }

    private static string Esc(string s) => (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"");
    private static string GetJsonValue(string json, string key)
    {
        string pat = "\"" + key + "\"";
        int i = json.IndexOf(pat, StringComparison.OrdinalIgnoreCase);
        if (i < 0) return null;
        i = json.IndexOf(':', i); if (i < 0) return null; i++;
        while (i < json.Length && char.IsWhiteSpace(json[i])) i++;
        if (i >= json.Length) return null;
        if (json[i] == '"') { int j = i + 1; while (j < json.Length && json[j] != '"') j++; return json.Substring(i + 1, j - (i + 1)); }
        return null;
    }

    private void Update()
    {
        try
        {
            var kb = Keyboard.current;
            if (kb != null && kb.f6Key.wasPressedThisFrame) show = !show;
        }
        catch { }
    }

    private void OnGUI()
    {
        if (!show) return;
        winRect = GUI.Window(98761, winRect, (GUI.WindowFunction)DrawWindow, "Jade Model - Editor (F6 fecha)");
    }

    private void DrawWindow(int id)
    {
        GUILayout.Label("Selecione o tipo e depois o modelo 3D");
        GUILayout.BeginHorizontal();
        if (GUILayout.Button("Player")) tab = "player";
        if (GUILayout.Button("NPC")) tab = "npc";
        if (GUILayout.Button("Mob")) tab = "mob";
        GUILayout.EndHorizontal();

        GUILayout.Space(6);
        GUILayout.Label("Tipo: " + tab.ToUpper());
        string cur = tab == "player" ? selectedPlayer : (tab == "npc" ? selectedNpc : selectedMob);
        GUILayout.Label("Modelo atual: " + (string.IsNullOrEmpty(cur) ? "(padrao)" : cur));

        GUILayout.Space(6);
        GUILayout.BeginHorizontal();
        if (GUILayout.Button("Limpar (padrao)"))
        {
            if (tab == "player") selectedPlayer = ""; else if (tab == "npc") selectedNpc = ""; else selectedMob = "";
            SaveConfig();
        }
        if (GUILayout.Button("Salvar")) SaveConfig();
        GUILayout.EndHorizontal();

        GUILayout.Space(6);
        GUILayout.Label("Modelos:");
        scroll = GUILayout.BeginScrollView(scroll, GUILayout.Height(320));
        var list = categories.ContainsKey(tab) ? categories[tab] : models;
        // para player também mostrar todos
        var showList = tab == "player" ? models : list;
        foreach (var m in showList)
        {
            bool isSel = (m == cur);
            string label = (isSel ? "> " : "  ") + m;
            if (GUILayout.Button(label))
            {
                if (tab == "player") selectedPlayer = m;
                else if (tab == "npc") selectedNpc = m;
                else selectedMob = m;
                SaveConfig();
            }
        }
        GUILayout.EndScrollView();

        GUILayout.Label(status);
        GUI.DragWindow();
    }
}
