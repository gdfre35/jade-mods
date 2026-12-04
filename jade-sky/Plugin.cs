using BepInEx;
using BepInEx.Unity.IL2CPP;
using BepInEx.Logging;
using UnityEngine;
using Il2CppInterop.Runtime.Injection;
using System;
using System.IO;

namespace JadeSky;

[BepInPlugin("jade.sky", "JadeSky", "1.0.0")]
public class Plugin : BasePlugin
{
    internal static ManualLogSource LogSrc;
    public override void Load()
    {
        LogSrc = Log;
        ClassInjector.RegisterTypeInIl2Cpp<SkyBehaviour>();
        var go = new GameObject("JadeSky");
        GameObject.DontDestroyOnLoad(go);
        go.hideFlags = HideFlags.HideAndDontSave;
        go.AddComponent<SkyBehaviour>();
        Log.LogInfo("JadeSky carregado.");
    }
}

public class SkyBehaviour : MonoBehaviour
{
    private float nextLog = 0f;
    private Material skyMat;
    private bool triedLoad = false;

    private void TryLoadTextureSky()
    {
        if (triedLoad) return;
        triedLoad = true;
        try
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string[] paths = new string[] {
                Path.Combine(baseDir, "BepInEx", "plugins", "JadeSky", "sky.jpg"),
                Path.Combine(baseDir, "BepInEx", "plugins", "JadeSky", "sky.png"),
                Path.Combine(baseDir, "BepInEx", "plugins", "sky.jpg"),
                Path.Combine(baseDir, "BepInEx", "plugins", "sky.png"),
                Path.Combine(baseDir, "sky.jpg"),
                Path.Combine(baseDir, "sky.png"),
                @"Z:\tmp\opencode\sky.jpg",
                @"Z:\tmp\opencode\sky.png",
                "/tmp/opencode/sky.jpg",
                "/tmp/opencode/sky.png"
            };
            foreach (var p in paths)
            {
                if (!File.Exists(p)) continue;
                var bytes = File.ReadAllBytes(p);
                var tex = new Texture2D(2, 2);
                if (ImageConversion.LoadImage(tex, bytes))
                {
                    tex.wrapMode = TextureWrapMode.Repeat;
                    Shader shader = Shader.Find("Unlit/Texture");
                    if (shader == null) shader = Shader.Find("UI/Default");
                    if (shader == null) shader = Shader.Find("Sprites/Default");
                    if (shader != null)
                    {
                        skyMat = new Material(shader);
                        skyMat.mainTexture = tex;
                        Plugin.LogSrc.LogInfo("Sky textura carregada: " + p + " shader=" + shader.name);
                        return;
                    }
                }
            }
            Plugin.LogSrc.LogInfo("Textura de céu não encontrada, usando cor sólida.");
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Sky tex erro: " + e.Message); }
    }

    private void LateUpdate()
    {
        try
        {
            TryLoadTextureSky();
            var cams = Camera.allCameras;
            foreach (var cam in cams)
            {
                if (cam == null) continue;
                if (cam.name == "Ungraded Player Names") continue;
                cam.clearFlags = CameraClearFlags.SolidColor;
                cam.backgroundColor = new Color(0.53f, 0.75f, 0.95f, 1f);
            }
            // se tiver textura, desenha um quad de céu? (simples: usa skybox material no RenderSettings)
            if (skyMat != null && RenderSettings.skybox != skyMat)
            {
                RenderSettings.skybox = skyMat;
            }
            if (Time.time > nextLog)
            {
                nextLog = Time.time + 10f;
                Plugin.LogSrc.LogInfo("Sky ativo. tex=" + (skyMat!=null) + " cams=" + (cams == null ? 0 : cams.Length));
            }
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Sky erro: " + e.Message); }
    }
}
