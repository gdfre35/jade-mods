using BepInEx;
using BepInEx.Unity.IL2CPP;
using BepInEx.Logging;
using UnityEngine;
using Il2CppInterop.Runtime.Injection;
using System;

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
    private bool applied = false;
    private float nextTry = 0f;

    private void Update()
    {
        if (applied || Time.time < nextTry) return;
        nextTry = Time.time + 3f;
        try
        {
            var cam = Camera.main;
            if (cam == null) return;
            cam.clearFlags = CameraClearFlags.Skybox;
            if (RenderSettings.skybox == null)
            {
                Shader shader = Shader.Find("Skybox/Procedural");
                if (shader == null) shader = Shader.Find("Skybox/6 Sided");
                if (shader == null) shader = Shader.Find("Skybox/Cubemap");
                if (shader != null)
                {
                    RenderSettings.skybox = new Material(shader);
                    Plugin.LogSrc.LogInfo("Skybox aplicado: " + shader.name);
                }
                else
                {
                    cam.clearFlags = CameraClearFlags.SolidColor;
                    cam.backgroundColor = new Color(0.45f, 0.7f, 1.0f, 1f);
                    Plugin.LogSrc.LogInfo("Sem shader de skybox, usando cor sólida.");
                }
            }
            else
            {
                Plugin.LogSrc.LogInfo("Skybox já existe.");
            }
            applied = true;
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Sky erro: " + e.Message); }
    }
}
