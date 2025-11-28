using System.Collections.Generic;
using System.Threading.Tasks;
using UnityEngine;

public class Blender : MonoBehaviour
{
    public enum State
    {
        Idle,
        Rendering,
        Finished
    }

    public static Blender instance;

    [Header("Blender binary")]
    // macOS Blender executable inside the .app
    private string blenderExe = "/Applications/Blender.app/Contents/MacOS/Blender";

    [Header("Python/Blender env (from your command)")]
    private string PYTHONHOME = "/Applications/Blender.app/Contents/Resources/4.5/python";
    private string PYTHONPATH = "/Applications/Blender.app/Contents/Resources/4.5/python/lib/python3.11";

    [Header("Script & Args")]
    private string blenderScript = "/Users/ajmaljamal/Desktop/blender_render/blender_render_binary.py";
    private string sceneJson = "/Users/ajmaljamal/Desktop/blender_render/blender_render_unity_base/Exports/SceneExport/scene.scnbin";
    private string outputPng = "/Users/ajmaljamal/Desktop/blender_render/output.png";

    private Texture2D outputTexture;

    public State state;

    private void Awake()
    {
        instance = this;
    }

    private void Start()
    {
        Init();
        //Render(outputPng);
    }

    public void Init()
    {
        state = State.Idle;
    }

    public async void Render(string outputPath)
    {
        state = State.Rendering;

        outputTexture = null;

        // Build the arg list equivalent to your shell command:
        // /Applications/Blender.app/.../Blender --background --python blender_render.py -- scene.json output.png
        var args = new[]
        {
            "--background",
            "--python", blenderScript,
            "--",
            sceneJson,
            outputPath,
            "960x540"
        };

        var env = new Dictionary<string, string>
        {
            { "PYTHONHOME", PYTHONHOME },
            { "PYTHONPATH", PYTHONPATH }
        };

        try
        {
            // Optional: make sure the Blender binary is executable (useful if copied into app bundle at runtime)
            // System.IO.File.SetAttributes(blenderExe, System.IO.FileAttributes.Normal); // no-op on macOS bundles

            var (code, so, se) = await ProcessRunner.RunAsync(blenderExe, args, env, timeoutMs: 600_000);

            Debug.Log($"[Blender] Exit: {code}");
            if (!string.IsNullOrEmpty(so)) Debug.Log($"[Blender STDOUT]\n{so}");
            if (!string.IsNullOrEmpty(se)) Debug.LogWarning($"[Blender STDERR]\n{se}");

            if (code == 0)
            {
                // TODO: load the produced PNG in Unity if you want:
                var bytes = System.IO.File.ReadAllBytes(outputPng);
                outputTexture = new Texture2D(2, 2, TextureFormat.RGBA32, false);
                outputTexture.LoadImage(bytes);
                state = State.Finished;
                // // use tex...
            }
            else
            {
                Debug.LogError("Blender process failed. See logs above.");
            }
        }
        catch (System.Exception ex)
        {
            Debug.LogError($"Failed to run Blender: {ex}");
        }
    }

    public Texture2D GetOutputTexture()
    {
        return outputTexture;
    }
}
