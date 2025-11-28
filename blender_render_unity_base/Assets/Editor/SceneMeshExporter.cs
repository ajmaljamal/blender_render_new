#if UNITY_EDITOR
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;

public class SceneMeshExporter : EditorWindow
{
    [Serializable]
    public class Float3
    {
        public float x;
        public float y;
        public float z;
        public Float3(float x, float y, float z)
        {
            this.x = x; this.y = y; this.z = z;
        }
    }

    [Serializable]
    public class Float2
    {
        public float u;
        public float v;
        public Float2(float u, float v)
        {
            this.u = u; this.v = v;
        }
    }

    [Serializable]
    public class Int3
    {
        public int a;
        public int b;
        public int c;
        public Int3(int a, int b, int c)
        {
            this.a = a; this.b = b; this.c = c;
        }
    }

    [Serializable]
    public class ExportItem
    {
        public List<Float3> vertices = new List<Float3>();
        public List<Float2> uvs = new List<Float2>();
        public List<Int3> faces = new List<Int3>();
        public string texture;
        public string name;
    }

    [Serializable]
    public class CameraInfo
    {
        public string name;
        public Float3 position;       // [x,y,z]
        public Float3 rotation;  // [x,y,z] degrees
        public Float3 forward;        // [x,y,z]
        public string projection;      // "Perspective" | "Orthographic"
        public float fov;              // perspective FOV (deg)
        public float orthographicSize; // orthographic size
        public float nearClip;
        public float farClip;
        public float aspect;
    }

    [Serializable]
    public class LightInfo
    {
        public string name;
        public string type;            // Directional/Point/Spot/Area
        public Float3 position;       // [x,y,z]
        public Float3 rotation;  // [x,y,z]
        public Float3 direction;      // [x,y,z] (forward)
        public float intensity;        // in Unity units (usually lux/candela equiv.)
        public float[] colorRGBA;      // [r,g,b,a] (0..1, gamma)
        public float range;            // for Point/Spot
        public float spotAngle;        // for Spot
        public bool shadows;
        public float shadowStrength;
    }

    [Serializable]
    public class ExportPayload
    {
        public List<ExportItem> items = new List<ExportItem>();
        public List<CameraInfo> cameras = new List<CameraInfo>();
        public List<LightInfo> lights = new List<LightInfo>();
    }

    private string exportFolder = "Exports/SceneExport";
    private string jsonFileName = "scene.json";
    //private bool bakeSkinnedMeshes = true;
    private bool worldSpace = false; // if true, exports vertices in world space

    [MenuItem("Tools/Export/Export Scene to JSON (vertices/uvs/faces + textures)")]
    public static void ShowWindow()
    {
        GetWindow<SceneMeshExporter>("Scene Exporter");
    }

    private void OnGUI()
    {
        GUILayout.Label("Scene Mesh Exporter", EditorStyles.boldLabel);
        exportFolder = EditorGUILayout.TextField("Export Folder (Project-relative or absolute)", exportFolder);
        jsonFileName = EditorGUILayout.TextField("JSON File Name", jsonFileName);
        //bakeSkinnedMeshes = EditorGUILayout.Toggle("Bake Skinned Meshes", bakeSkinnedMeshes);
        worldSpace = EditorGUILayout.Toggle("Export in World Space", worldSpace);

        if (GUILayout.Button("Export"))
        {
            try
            {
                Export();
                EditorUtility.DisplayDialog("Success", "Export completed.", "OK");
                EditorUtility.RevealInFinder(ResolveExportFolder(exportFolder));
            }
            catch (Exception ex)
            {
                Debug.LogException(ex);
                EditorUtility.DisplayDialog("Error", ex.Message, "OK");
            }
        }
    }

    private static string ResolveExportFolder(string path)
    {
        // Accept absolute or project-relative. If project-relative, place under project root.
        if (Path.IsPathRooted(path)) return path;
        var projRoot = Path.GetFullPath(Path.Combine(Application.dataPath, ".."));
        return Path.GetFullPath(Path.Combine(projRoot, path));
    }

    private void Export()
    {
        string outDir = ResolveExportFolder(exportFolder);
        Directory.CreateDirectory(outDir);
        string texturesDir = Path.Combine(outDir, "textures");
        Directory.CreateDirectory(texturesDir);

        var payload = new ExportPayload();

        // Collect MeshRenderers
        foreach (var mf in GameObject.FindObjectsByType<MeshFilter>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
        {
            var mr = mf.GetComponent<MeshRenderer>();
            if (!mr || !mr.enabled || !mf.sharedMesh) continue;

            ExportMeshObject(payload, mf.sharedMesh, mf.transform, mr.sharedMaterials, texturesDir, mf.name);
        }

        // Collect SkinnedMeshRenderers
        foreach (var smr in GameObject.FindObjectsByType<SkinnedMeshRenderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
        {
            if (!smr || !smr.enabled) continue;

            Mesh meshToUse = smr.sharedMesh;
            if (!meshToUse) continue;

            //Mesh baked = null;
            //if (bakeSkinnedMeshes)
            //{
            //    baked = new Mesh();
            //    smr.BakeMesh(baked, true);
            //    meshToUse = baked;
            //}

            ExportMeshObject(payload, meshToUse, smr.transform, smr.sharedMaterials, texturesDir, smr.name);

            //if (baked) DestroyImmediate(baked);
        }

        // ----- Cameras -----
        ExportCameras(payload);

        // ----- Lights -----
        ExportLights(payload);

        // Write JSON
        var jsonPath = Path.Combine(outDir, jsonFileName);
        var json = JsonUtility.ToJson(payload, true);
        File.WriteAllText(jsonPath, json);
        AssetDatabase.Refresh();

        Debug.Log($"Scene exported to: {jsonPath}");
    }

    private void ExportMeshObject(
        ExportPayload payload,
        Mesh mesh,
        Transform t,
        Material[] materials,
        string texturesDir,
        string objName)
    {
        // Mesh sanity
        if (!mesh) return;
        if (!mesh.isReadable)
        {
            Debug.LogWarning($"Mesh '{objName}' is not readable. Enable Read/Write in import settings.");
            return;
        }

        // Submesh handling: one export item per submesh (so each can have its own texture)
        int submeshCount = Math.Max(1, mesh.subMeshCount);
        var verts = mesh.vertices;
        var uvs = new List<Vector2>(verts.Length);
        mesh.GetUVs(0, uvs);
        bool hasUV = uvs != null && uvs.Count == verts.Length;

        for (int sub = 0; sub < submeshCount; sub++)
        {
            var indices = mesh.GetIndices(sub);
            if (indices == null || indices.Length == 0) continue;

            // Build a compact vertex buffer only containing vertices referenced by this submesh
            var unique = new Dictionary<int, int>(); // oldIndex -> newIndex
            var newVerts = new List<Vector3>();
            var newUVs = new List<Vector2>();

            int triCount = indices.Length / 3;
            var remappedTris = new List<int>(indices.Length);

            for (int i = 0; i < indices.Length; i++)
            {
                int oldIdx = indices[i];
                if (!unique.TryGetValue(oldIdx, out int newIdx))
                {
                    newIdx = newVerts.Count;
                    unique[oldIdx] = newIdx;

                    var v = verts[oldIdx];
                    if (worldSpace) v = t.TransformPoint(v);
                    newVerts.Add(v);

                    if (hasUV) newUVs.Add(uvs[oldIdx]);
                }
                remappedTris.Add(newIdx);
            }

            // Prepare export item
            var item = new ExportItem();
            item.name = $"{objName}_sub{sub}";

            foreach (var v in newVerts)
                item.vertices.Add(new Float3(v.x, v.y, v.z));

            if (hasUV)
                foreach (var uv in newUVs)
                    item.uvs.Add(new Float2(uv.x, uv.y));

            for (int tIdx = 0; tIdx < remappedTris.Count; tIdx += 3)
            {
                item.faces.Add(new Int3(
                    remappedTris[tIdx],
                    remappedTris[tIdx + 1],
                    remappedTris[tIdx + 2]
                ));
            }

            // Save texture and assign path
            string texPath = SaveMaterialTexture(materials, sub, texturesDir, item.name);
            item.texture = texPath ?? "";

            payload.items.Add(item);
        }
    }

    // ---------- Cameras ----------
    private void ExportCameras(ExportPayload payload)
    {
        // Use all enabled Cameras in scene
        var cameras = GameObject.FindObjectsByType<Camera>(FindObjectsInactive.Exclude, FindObjectsSortMode.None);
        foreach (var cam in cameras)
        {
            if (!cam || !cam.enabled) continue;

            var t = cam.transform;
            Vector3 angles = t.rotation.eulerAngles;
            if (angles.x > 180) angles.x -= 360;
            if (angles.y > 180) angles.y -= 360;
            if (angles.z > 180) angles.z -= 360;

            var info = new CameraInfo
            {
                name = cam.name,
                position = ToFloat3(t.position),
                rotation = ToFloat3(angles),
                forward = ToFloat3(t.forward),
                projection = cam.orthographic ? "Orthographic" : "Perspective",
                fov = cam.orthographic ? 0f : cam.fieldOfView,
                orthographicSize = cam.orthographic ? cam.orthographicSize : 0f,
                nearClip = cam.nearClipPlane,
                farClip = cam.farClipPlane,
                aspect = cam.aspect
            };

            payload.cameras.Add(info);
        }
    }

    // ---------- Lights ----------
    private void ExportLights(ExportPayload payload)
    {
        var lights = GameObject.FindObjectsByType<Light>(FindObjectsInactive.Exclude, FindObjectsSortMode.None);
        foreach (var l in lights)
        {
            if (!l || !l.enabled) continue;

            var t = l.transform;
            Vector3 angles = t.rotation.eulerAngles;
            if (angles.x > 180) angles.x -= 360;
            if (angles.y > 180) angles.y -= 360;
            if (angles.z > 180) angles.z -= 360;

            var li = new LightInfo
            {
                name = l.name,
                type = l.type.ToString(), // Directional, Point, Spot, Area (Editor only)
                position = ToFloat3(t.position),
                rotation = ToFloat3(angles),
                direction = ToFloat3(t.forward),
                intensity = l.intensity,
                colorRGBA = new float[] { l.color.r, l.color.g, l.color.b, l.color.a },
                range = l.type == LightType.Point || l.type == LightType.Spot ? l.range : 0f,
                spotAngle = l.type == LightType.Spot ? l.spotAngle : 0f,
                shadows = l.shadows != LightShadows.None,
                shadowStrength = l.shadowStrength
            };

            if (li.type == "Directional")
                li.type = "Sun";

            payload.lights.Add(li);
        }
    }

    private string SaveMaterialTexture(Material[] materials, int submeshIndex, string texturesDir, string basename)
    {
        Texture tex = null;
        if (materials != null && submeshIndex < materials.Length && materials[submeshIndex] != null)
        {
            var mat = materials[submeshIndex];

            // Try common texture slots by priority
            tex = TryGetFirstTexture(mat, "_BaseMap", "_MainTex", "_BaseColorMap", "_Albedo", "_BaseColorTexture");
        }

        if (tex == null) return null;

        // Handle Texture2D (typical), RenderTexture, and non-readable cases
        Texture2D sourceTex2D = tex as Texture2D;

        string safeName = MakeSafeFileName(basename);
        string filePath = Path.Combine(texturesDir, $"{safeName}.png");

        // If the texture is an imported asset, prefer copying original file if possible
        string copied = TryCopyImportedTextureAsset(sourceTex2D, filePath);
        if (!string.IsNullOrEmpty(copied))
        {
            // Return relative path (relative to export root)
            return $"textures/{Path.GetFileName(copied)}";
        }

        // Otherwise, read pixels and encode
        Texture2D readable = MakeTextureReadable(tex);
        if (readable == null)
        {
            Debug.LogWarning($"Could not read pixels from texture '{tex.name}'. Skipping texture save.");
            return null;
        }

        byte[] png = readable.EncodeToPNG();
        File.WriteAllBytes(filePath, png);

        if (readable != sourceTex2D) DestroyImmediate(readable);

        return $"textures/{Path.GetFileName(filePath)}";
    }

    private static string MakeSafeFileName(string name)
    {
        foreach (var c in Path.GetInvalidFileNameChars())
            name = name.Replace(c, '_');
        return name;
    }

    private static Texture TryGetFirstTexture(Material mat, params string[] textureProps)
    {
        foreach (var p in textureProps)
        {
            if (mat.HasProperty(p))
            {
                var t = mat.GetTexture(p);
                if (t != null) return t;
            }
        }
        // Fallback: scan all texture properties
        var shader = mat.shader;
        int count = ShaderUtil.GetPropertyCount(shader);
        for (int i = 0; i < count; i++)
        {
            if (ShaderUtil.GetPropertyType(shader, i) == ShaderUtil.ShaderPropertyType.TexEnv)
            {
                string name = ShaderUtil.GetPropertyName(shader, i);
                var t = mat.GetTexture(name);
                if (t != null) return t;
            }
        }
        return null;
    }

    private static Texture2D MakeTextureReadable(Texture tex)
    {
        int w = tex.width;
        int h = tex.height;
        var prev = RenderTexture.active;

        var rt = RenderTexture.GetTemporary(w, h, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
        try
        {
            Graphics.Blit(tex, rt);
            RenderTexture.active = rt;
            var tex2D = new Texture2D(w, h, TextureFormat.RGBA32, false, false);
            tex2D.ReadPixels(new Rect(0, 0, w, h), 0, 0);
            tex2D.Apply(false, false);
            return tex2D;
        }
        catch
        {
            return null;
        }
        finally
        {
            RenderTexture.active = prev;
            RenderTexture.ReleaseTemporary(rt);
        }
    }

    private static string TryCopyImportedTextureAsset(Texture2D tex, string targetPath)
    {
        if (tex == null) return null;

        string assetPath = AssetDatabase.GetAssetPath(tex);
        if (string.IsNullOrEmpty(assetPath) || assetPath.StartsWith("Library/")) return null;

        // assetPath might be .png, .jpg, .tga, etc.
        try
        {
            var absSrc = Path.GetFullPath(Path.Combine(Application.dataPath, "..", assetPath));
            var finalPath = Path.ChangeExtension(targetPath, Path.GetExtension(absSrc));
            Directory.CreateDirectory(Path.GetDirectoryName(finalPath));
            File.Copy(absSrc, finalPath, true);
            return finalPath;
        }
        catch (Exception e)
        {
            Debug.LogWarning($"Failed to copy texture asset from {assetPath}: {e.Message}");
            return null;
        }
    }

    private static Float3 ToFloat3(Vector3 v)
    {
        Float3 final = new Float3(v.x, v.y, v.z);
        return final;
    }

    public static Vector3 ToBlenderEulerXYZ(Quaternion qUnity)
    {
        // Change-of-basis using quaternions:
        // Map Unity (X right, Y up, Z fwd) to Blender (X right, Z up, Y fwd)
        // C ~ Rx(+90°) then RY(180°) to fix handedness
        Quaternion C = Quaternion.Euler(90f, 180f, 0f);

        // qB = C * qU * inverse(C)
        Quaternion qBlender = C * qUnity * Quaternion.Inverse(C);

        // Get Blender-friendly Euler in XYZ order:
        // Unity's .eulerAngles is ZXY; so force XYZ via manual conversion
        // Easiest: use Matrix4x4 to get XYZ eulers
        Matrix4x4 m = Matrix4x4.Rotate(qBlender);
        Vector3 eXYZ = ExtractEulerXYZ(m); // Implement a standard XYZ extraction
        return eXYZ;
    }

    static Vector3 ExtractEulerXYZ(in Matrix4x4 m)
    {
        float sy = Mathf.Clamp(m.m02, -1f, 1f);
        float y = Mathf.Asin(sy);
        float cy = Mathf.Cos(y);

        float x, z;
        if (cy > 1e-6f)
        {
            x = Mathf.Atan2(-m.m12, m.m22);
            z = Mathf.Atan2(-m.m01, m.m00);
        }
        else
        {
            // Gimbal case
            x = Mathf.Atan2(m.m21, m.m11);
            z = 0f;
        }

        return new Vector3(x, y, z) * Mathf.Rad2Deg;
    }
}
#endif