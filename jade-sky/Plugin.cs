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
    private bool logged = false;

    private void LateUpdate()
    {
        try
        {
            var cams = Camera.allCameras;
            foreach (var cam in cams)
            {
                if (cam == null) continue;
                if (cam.name == "Ungraded Player Names") continue;
                cam.clearFlags = CameraClearFlags.Skybox;
                // fundo de fallback caso skybox não renderize
                cam.backgroundColor = new Color(0.53f, 0.75f, 0.95f, 1f);
            }

            // ilumina ambiente (skybox preto pode ser falta de luz/ambiente)
            RenderSettings.ambientMode = UnityEngine.Rendering.AmbientMode.Flat;
            RenderSettings.ambientLight = new Color(0.75f, 0.8f, 0.9f, 1f);
            RenderSettings.ambientIntensity = 1.2f;

            var sb = RenderSettings.skybox;
            if (sb != null)
            {
                try {
                    // propriedades comuns de skybox procedural
                    if (sb.HasProperty("_Exposure")) sb.SetFloat("_Exposure", 1.3f);
                    if (sb.HasProperty("_AtmosphereThickness")) sb.SetFloat("_AtmosphereThickness", 1.0f);
                    if (sb.HasProperty("_SkyTint")) sb.SetColor("_SkyTint", new Color(0.5f, 0.7f, 1f, 1f));
                    if (sb.HasProperty("_GroundColor")) sb.SetColor("_GroundColor", new Color(0.3f, 0.35f, 0.4f, 1f));
                    if (sb.HasProperty("_SunSize")) sb.SetFloat("_SunSize", 0.04f);
                    if (sb.HasProperty("_SunSizeConvergence")) sb.SetFloat("_SunSizeConvergence", 5f);
                    if (sb.HasProperty("_Tint")) sb.SetColor("_Tint", new Color(0.7f, 0.8f, 1f, 1f));
                } catch { }
            }

            if (!logged || Time.time > nextLog)
            {
                logged = true;
                nextLog = Time.time + 10f;
                string sname = sb != null ? sb.name : "(null)";
                string shname = (sb != null && sb.shader != null) ? sb.shader.name : "(null)";
                Plugin.LogSrc.LogInfo("Sky ativo. cams=" + (cams == null ? 0 : cams.Length) + " skybox=" + sname + " shader=" + shname);
                if (sb != null && sb.shader != null)
                {
                    try {
                        int pc = sb.shader.GetPropertyCount();
                        Plugin.LogSrc.LogInfo("Skybox shader props=" + pc);
                        for (int i=0;i<pc && i<30;i++) {
                            string pn = sb.shader.GetPropertyName(i);
                            Plugin.LogSrc.LogInfo("  prop: " + pn);
                        }
                    } catch (Exception e) { Plugin.LogSrc.LogInfo("props err: " + e.Message); }
                }
            }
        }
        catch (Exception e) { Plugin.LogSrc.LogWarning("Sky erro: " + e.Message); }
    }
}
