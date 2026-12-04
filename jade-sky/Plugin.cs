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
    private float nextLog = 0f;
    private Material skyMat;

    private void LateUpdate()
    {
        try
        {
            // força céu azul (independente da câmera)
            var cams = Camera.allCameras;
            foreach (var cam in cams)
            {
                if (cam == null) continue;
                // não mexe em cameras de overlay/UI
                if (cam.name == "Ungraded Player Names") continue;
                cam.clearFlags = CameraClearFlags.SolidColor;
                cam.backgroundColor = new Color(0.53f, 0.75f, 0.95f, 1f);
            }

            if (Time.time > nextLog)
            {
                nextLog = Time.time + 10f;
                Plugin.LogSrc.LogInfo("Sky ativo (azul). cams=" + (cams == null ? 0 : cams.Length));
            }
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Sky erro: " + e.Message); }
    }
}
