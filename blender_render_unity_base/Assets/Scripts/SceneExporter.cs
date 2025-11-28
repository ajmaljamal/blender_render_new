using System;
using System.IO;
using System.IO.Compression;
using System.Collections.Generic;
using UnityEngine;

public class SceneExporter
{
    // ====== UI ======
    private static string exportFolder = "Exports/SceneExport";
    private static string fileName = "scene.scnbin";
    private static bool worldSpace = true;
    private static bool quantize = true;           // Quantize positions/uvs to Int16 (lossy)
    private static bool gzip = true;               // Wrap the whole .scnbin in GZip
    private static bool includeCameras = true;
    private static bool includeLights = true;


    // ====== Binary layout ======
    // File:
    // [4] magic 'SCNB'
    // [u16] version = 1
    // [u8 ] flags: bit0=gzipWrapped(only for reader convenience hint)
    // [u32] itemCount
    // [u32] cameraCount
    // [u32] lightCount
    //
    // Each Item:
    // [u16] nameLen, [name bytes UTF8]
    // [u16] texLen,  [tex bytes UTF8] ("" if none)
    // [u8 ]  geomFlags: bit0=quantized, bit1=hasUVs, bit2=indices32
    // If quantized:
    //   [float32 * 3] posMin, [float32 * 3] posExtent
    //   if hasUVs: [float32 * 2] uvMin, [float32 * 2] uvExtent
    // [u32] vertexCount
    // If quantized: [int16 * 3 * V] positions; else [float32 * 3 * V]
    // If hasUVs:    If quantized: [int16 * 2 * V] uvs; else [float32 * 2 * V]
    // [u32] indexCount
    // [u16 or u32] indices
    //
    // Cameras:
    // [u16] nameLen, [name]
    // [float32 * 3] position
    // [float32 * 3] rotationDeg
    // [float32 * 3] forward
    // [u8]  projection: 0=Perspective,1=Orthographic
    // [float32] fov
    // [float32] orthoSize
    // [float32] near, [float32] far, [float32] aspect
    //
    // Lights:
    // [u16] nameLen, [name]
    // [u8 ] type: 0=Sun,1=Point,2=Spot,3=Area
    // [float32 * 3] position
    // [float32 * 3] rotationDeg
    // [float32 * 3] direction
    // [float32] intensity
    // [float32 * 4] colorRGBA
    // [float32] range
    // [float32] spotAngle
    // [u8] shadows (0/1)
    // [float32] shadowStrength

    // Put at class scope (reuse everywhere)
    private static readonly string[] COMMON_COLOR_PROPS =
    {
    "_BaseColor", "_Color", "_TintColor", "_BaseColorFactor"
};

    private static readonly string[] COMMON_ALBEDO_TEX_PROPS =
    {
    "_BaseMap", "_MainTex", "_BaseColorMap", "_Albedo", "_BaseColorTexture", "_BaseColorTex"
};

    private static readonly string[] COMMON_METAL_GLOSS_TEX_PROPS =
    {
    "_MetallicGlossMap", "_MaskMap", "_SpecGlossMap", "_RoughnessMap"
};

    private static readonly string[] COMMON_FLOAT_PROPS_SMOOTHNESS = { "_Smoothness", "_Glossiness", "_Roughness" };
    private static readonly string[] COMMON_FLOAT_PROPS_METALLIC = { "_Metallic", "_Metalness" };

    private static Color TryGetFirstColor(Material mat, params string[] props)
    {
        // 1) User-provided props first
        foreach (var p in props)
            if (mat.HasProperty(p)) return mat.GetColor(p);

        // 2) Common fallbacks
        foreach (var p in COMMON_COLOR_PROPS)
            if (mat.HasProperty(p)) return mat.GetColor(p);

#if UNITY_EDITOR
        // 3) Editor-only deep scan (kept for convenience while in Editor)
        var shader = mat.shader;
        int count = UnityEditor.ShaderUtil.GetPropertyCount(shader);
        for (int i = 0; i < count; i++)
        {
            if (UnityEditor.ShaderUtil.GetPropertyType(shader, i) == UnityEditor.ShaderUtil.ShaderPropertyType.Color)
            {
                string n = UnityEditor.ShaderUtil.GetPropertyName(shader, i);
                return mat.GetColor(n);
            }
        }
#endif
        return Color.white;
    }

    private static float TryGetFirstFloat(Material mat, params string[] props)
    {
        foreach (var p in props)
            if (mat.HasProperty(p)) return mat.GetFloat(p);

        // If caller asked for smoothness or metallic, try common names
        if (props != null && props.Length > 0)
        {
            bool wantSmooth = Array.Exists(props, s => s.IndexOf("Smooth", StringComparison.OrdinalIgnoreCase) >= 0
                                                  || s.IndexOf("Gloss", StringComparison.OrdinalIgnoreCase) >= 0
                                                  || s.IndexOf("Rough", StringComparison.OrdinalIgnoreCase) >= 0);
            bool wantMetal = Array.Exists(props, s => s.IndexOf("Metal", StringComparison.OrdinalIgnoreCase) >= 0);

            if (wantSmooth)
                foreach (var p in COMMON_FLOAT_PROPS_SMOOTHNESS)
                    if (mat.HasProperty(p)) return mat.GetFloat(p);

            if (wantMetal)
                foreach (var p in COMMON_FLOAT_PROPS_METALLIC)
                    if (mat.HasProperty(p)) return mat.GetFloat(p);
        }

#if UNITY_EDITOR
        // Editor-only deep scan
        var shader = mat.shader;
        int count = UnityEditor.ShaderUtil.GetPropertyCount(shader);
        for (int i = 0; i < count; i++)
        {
            var t = UnityEditor.ShaderUtil.GetPropertyType(shader, i);
            if (t == UnityEditor.ShaderUtil.ShaderPropertyType.Float || t == UnityEditor.ShaderUtil.ShaderPropertyType.Range)
            {
                string n = UnityEditor.ShaderUtil.GetPropertyName(shader, i);
                return mat.GetFloat(n);
            }
        }
#endif
        return 0f;
    }

    private static Texture TryGetFirstTexture(Material mat, params string[] props)
    {
        // 1) Given props
        foreach (var p in props)
            if (mat.HasProperty(p))
            {
                var t = mat.GetTexture(p);
                if (t) return t;
            }

        // 2) Common albedo-like props
        foreach (var p in COMMON_ALBEDO_TEX_PROPS)
            if (mat.HasProperty(p))
            {
                var t = mat.GetTexture(p);
                if (t) return t;
            }

#if UNITY_EDITOR
        // 3) Editor-only deep scan
        var shader = mat.shader;
        int count = UnityEditor.ShaderUtil.GetPropertyCount(shader);
        for (int i = 0; i < count; i++)
        {
            if (UnityEditor.ShaderUtil.GetPropertyType(shader, i) == UnityEditor.ShaderUtil.ShaderPropertyType.TexEnv)
            {
                string n = UnityEditor.ShaderUtil.GetPropertyName(shader, i);
                var t = mat.GetTexture(n);
                if (t) return t;
            }
        }
#endif
        return null;
    }


    private static string ResolveExportFolder(string path)
    {
        if (Path.IsPathRooted(path)) return path;
        var projRoot = Path.GetFullPath(Path.Combine(Application.dataPath, ".."));
        return Path.GetFullPath(Path.Combine(projRoot, path));
    }

    public static void Export()
    {
        string outDir = ResolveExportFolder(exportFolder);
        Directory.CreateDirectory(outDir);
        string texturesDir = Path.Combine(outDir, "textures");
        Directory.CreateDirectory(texturesDir);

        // Collect mesh items (one per submesh, like your JSON exporter)
        var items = new List<ExportItemBin>();

        foreach (var mf in GameObject.FindObjectsByType<MeshFilter>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
        {
            var mr = mf.GetComponent<MeshRenderer>();
            if (!mr || !mr.enabled || !mf.sharedMesh) continue;
            ExportMeshObject(items, mf.sharedMesh, mf.transform, mr.sharedMaterials, texturesDir, mf.name);
        }

        foreach (var smr in GameObject.FindObjectsByType<SkinnedMeshRenderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
        {
            if (!smr || !smr.enabled || !smr.sharedMesh) continue;
            ExportMeshObject(items, smr.sharedMesh, smr.transform, smr.sharedMaterials, texturesDir, smr.name);
        }

        // Collect cameras/lights
        var cameras = includeCameras ? CollectCameras() : new List<CameraInfoBin>();
        var lights = includeLights ? CollectLights() : new List<LightInfoBin>();

        // Write file
        var binPath = Path.Combine(outDir, fileName);
        using (var fs = new FileStream(binPath, FileMode.Create, FileAccess.Write))
        using (var maybeGz = gzip ? (Stream)new GZipStream(fs, System.IO.Compression.CompressionLevel.Optimal, leaveOpen: false) : fs)
        using (var bw = new BinaryWriter(maybeGz))
        {
            // header
            bw.Write(new byte[] { (byte)'S', (byte)'C', (byte)'N', (byte)'B' });
            bw.Write((ushort)3); // version
            byte headerFlags = (byte)(gzip ? 1 : 0);
            bw.Write(headerFlags);

            bw.Write((UInt32)items.Count);
            bw.Write((UInt32)cameras.Count);
            bw.Write((UInt32)lights.Count);

            // items
            foreach (var it in items)
            {
                WriteString(bw, it.name);
                WriteString(bw, it.textureRelPath ?? "");
                byte geomFlags = 0;
                if (quantize) geomFlags |= 1 << 0;
                if (it.hasUV) geomFlags |= 1 << 1;
                bool indices32 = it.needs32BitIndices;
                if (indices32) geomFlags |= 1 << 2;
                bw.Write(geomFlags);

                bw.Write(it.baseColor.r);
                bw.Write(it.baseColor.g);
                bw.Write(it.baseColor.b);
                bw.Write(it.baseColor.a);

                // NEW: metallic/smoothness + pbr map + flags
                bw.Write(it.metallic);
                bw.Write(it.smoothness);
                WriteString(bw, it.pbrTexRelPath ?? "");
                bw.Write(it.pbrFlags);

                if (quantize)
                {
                    WriteVec3(bw, it.posMin);
                    WriteVec3(bw, it.posExtent);
                    if (it.hasUV)
                    {
                        bw.Write(it.uvMin.x); bw.Write(it.uvMin.y);
                        bw.Write(it.uvExtent.x); bw.Write(it.uvExtent.y);
                    }
                }

                bw.Write((UInt32)it.positions.Count);

                if (quantize)
                {
                    foreach (var p in it.positions)
                    {
                        var q = QuantizeVec3(p, it.posMin, it.posExtent);
                        bw.Write(q.x); bw.Write(q.y); bw.Write(q.z); // Int16
                    }
                    if (it.hasUV)
                    {
                        foreach (var uv in it.uvs)
                        {
                            var q = QuantizeVec2(uv, it.uvMin, it.uvExtent);
                            bw.Write(q.x); bw.Write(q.y); // Int16
                        }
                    }
                }
                else
                {
                    foreach (var p in it.positions) { WriteVec3(bw, p); }
                    if (it.hasUV) { foreach (var uv in it.uvs) { bw.Write(uv.x); bw.Write(uv.y); } }
                }

                bw.Write((UInt32)it.indices.Count);
                if (indices32)
                {
                    foreach (var idx in it.indices) bw.Write((UInt32)idx);
                }
                else
                {
                    foreach (var idx in it.indices) bw.Write((UInt16)idx);
                }
            }

            // cameras
            foreach (var c in cameras)
            {
                WriteString(bw, c.name);
                WriteVec3(bw, c.position);
                WriteVec3(bw, c.rotationDeg);
                WriteVec3(bw, c.forward);
                bw.Write((byte)(c.projection == "Orthographic" ? 1 : 0));
                bw.Write(c.fov);
                bw.Write(c.orthoSize);
                bw.Write(c.nearClip);
                bw.Write(c.farClip);
                bw.Write(c.aspect);
            }

            // lights
            foreach (var l in lights)
            {
                WriteString(bw, l.name);
                bw.Write((byte)ToLightTypeByte(l.type));
                WriteVec3(bw, l.position);
                WriteVec3(bw, l.rotationDeg);
                WriteVec3(bw, l.direction);
                bw.Write(l.intensity);
                bw.Write(l.color.r); bw.Write(l.color.g); bw.Write(l.color.b); bw.Write(l.color.a);
                bw.Write(l.range);
                bw.Write(l.spotAngle);
                bw.Write((byte)(l.shadows ? 1 : 0));
                bw.Write(l.shadowStrength);
            }
        }

        Debug.Log($"Binary scene exported to: {binPath}");
    }

    // ====== Data structs ======
    private class ExportItemBin
    {
        public string name;
        public string textureRelPath;
        public List<Vector3> positions = new List<Vector3>();
        public List<Vector2> uvs = new List<Vector2>();
        public List<int> indices = new List<int>();
        public bool hasUV;
        public bool needs32BitIndices;

        // quantization params
        public Vector3 posMin, posMax, posExtent;
        public Vector2 uvMin, uvMax, uvExtent;

        // NEW: base color to multiply with texture (or use alone if no texture)
        public Color baseColor = Color.white;

        // inside ExportItemBin
        public float metallic = 0f;
        public float smoothness = 0.5f;
        public string pbrTexRelPath = "";
        public byte pbrFlags = 0; // bit0: smoothness in alpha, bit1: texture is roughness (not metallicgloss)

    }

    private class CameraInfoBin
    {
        public string name;
        public Vector3 position, rotationDeg, forward;
        public string projection;
        public float fov, orthoSize, nearClip, farClip, aspect;
    }

    private class LightInfoBin
    {
        public string name;
        public string type; // "Sun" | "Point" | "Spot" | "Area"
        public Vector3 position, rotationDeg, direction;
        public float intensity, range, spotAngle, shadowStrength;
        public Color color;
        public bool shadows;
    }

    // ====== Mesh collection (based on your JSON exporter flow) ======
    private static void ExportMeshObject(List<ExportItemBin> items, Mesh mesh, Transform t, Material[] materials, string texturesDir, string objName)
    {
        if (!mesh) return;
        if (!mesh.isReadable)
        {
            Debug.LogWarning($"Mesh '{objName}' not readable. Enable Read/Write.");
            return;
        }

        var verts = mesh.vertices;
        var uvs = new List<Vector2>(verts.Length);
        mesh.GetUVs(0, uvs);
        bool hasUV = (uvs != null && uvs.Count == verts.Length);

        int submeshCount = Math.Max(1, mesh.subMeshCount);
        for (int sub = 0; sub < submeshCount; sub++)
        {
            var indices = mesh.GetIndices(sub);
            if (indices == null || indices.Length == 0) continue;

            var unique = new Dictionary<int, int>(1024);
            var newVerts = new List<Vector3>();
            var newUVs = new List<Vector2>();
            var remapped = new List<int>(indices.Length);

            for (int i = 0; i < indices.Length; i++)
            {
                int old = indices[i];
                if (!unique.TryGetValue(old, out int ni))
                {
                    ni = newVerts.Count;
                    unique[old] = ni;

                    var v = verts[old];
                    if (worldSpace) v = t.TransformPoint(v);
                    newVerts.Add(v);
                    if (hasUV) newUVs.Add(uvs[old]);
                }
                remapped.Add(ni);
            }

            var item = new ExportItemBin
            {
                name = $"{objName}_sub{sub}",
                hasUV = hasUV
            };

            item.positions.AddRange(newVerts);
            if (hasUV) item.uvs.AddRange(newUVs);
            item.indices.AddRange(remapped);

            // 16 vs 32-bit indices
            item.needs32BitIndices = (item.positions.Count > 65535);

            // texture path
            string texPath = SaveMaterialTexture(materials, sub, texturesDir, item.name);
            if (!string.IsNullOrEmpty(texPath))
                item.textureRelPath = $"textures/{Path.GetFileName(texPath)}";
            else
                item.textureRelPath = "";

            Color baseCol = Color.white;
            if (materials != null && sub < materials.Length && materials[sub] != null)
            {
                var mat = materials[sub];
                baseCol = TryGetFirstColor(mat, "_BaseColor", "_Color", "_TintColor");
            }
            item.baseColor = baseCol;

            // PBR params (defaults)
            item.metallic = 0f;
            item.smoothness = 0.5f;

            // If there is a material for this submesh, read common Unity props
            if (materials != null && sub < materials.Length && materials[sub] != null)
            {
                var mat = materials[sub];

                // Metallic (Standard/URP Lit)
                item.metallic = Mathf.Clamp01(TryGetFirstFloat(mat, "_Metallic", "_Metalness"));

                // Smoothness (Unity uses Smoothness; sometimes named Glossiness)
                float gloss = TryGetFirstFloat(mat, "_Smoothness", "_Glossiness");
                item.smoothness = Mathf.Clamp01(gloss);

                // Try MetallicGloss map (Unity Standard/URP: smoothness in alpha of Metallic map)
                string mg = SaveMaterialTextureProp(mat, "_MetallicGlossMap", texturesDir, item.name);
                if (!string.IsNullOrEmpty(mg))
                {
                    item.pbrTexRelPath = $"textures/{Path.GetFileName(mg)}";
                    item.pbrFlags |= 1 << 0; // smoothness in alpha
                }
                else
                {
                    // (Optional) If you keep roughness maps instead in your content:
                    string rough = SaveMaterialTextureProp(mat, "_RoughnessMap", texturesDir, item.name);
                    if (!string.IsNullOrEmpty(rough))
                    {
                        item.pbrTexRelPath = $"textures/{Path.GetFileName(rough)}";
                        item.pbrFlags |= 1 << 1; // texture is roughness directly
                    }
                }
            }

            // quantization ranges
            if (item.positions.Count > 0)
            {
                var min = item.positions[0];
                var max = item.positions[0];
                for (int i = 1; i < item.positions.Count; i++)
                {
                    var p = item.positions[i];
                    min = Vector3.Min(min, p);
                    max = Vector3.Max(max, p);
                }
                item.posMin = min;
                item.posMax = max;
                item.posExtent = Vector3.Max(max - min, new Vector3(1e-6f, 1e-6f, 1e-6f));
            }
            if (hasUV && item.uvs.Count > 0)
            {
                var min = item.uvs[0];
                var max = item.uvs[0];
                for (int i = 1; i < item.uvs.Count; i++)
                {
                    var u = item.uvs[i];
                    min = Vector2.Min(min, u);
                    max = Vector2.Max(max, u);
                }
                item.uvMin = min;
                item.uvMax = max;
                item.uvExtent = Vector2.Max(max - min, new Vector2(1e-6f, 1e-6f));
            }

            items.Add(item);
        }
    }

    private static short2 QuantizeVec2(Vector2 v, Vector2 min, Vector2 extent)
    {
        float qx = Mathf.Clamp01((v.x - min.x) / extent.x);
        float qy = Mathf.Clamp01((v.y - min.y) / extent.y);
        return new short2
        {
            x = (short)Mathf.RoundToInt(qx * 32767f),
            y = (short)Mathf.RoundToInt(qy * 32767f)
        };
    }

    private static short3 QuantizeVec3(Vector3 v, Vector3 min, Vector3 extent)
    {
        float qx = Mathf.Clamp01((v.x - min.x) / extent.x);
        float qy = Mathf.Clamp01((v.y - min.y) / extent.y);
        float qz = Mathf.Clamp01((v.z - min.z) / extent.z);
        return new short3
        {
            x = (short)Mathf.RoundToInt(qx * 32767f),
            y = (short)Mathf.RoundToInt(qy * 32767f),
            z = (short)Mathf.RoundToInt(qz * 32767f)
        };
    }

    private struct short2 { public short x, y; }
    private struct short3 { public short x, y, z; }

    // ====== Cameras / Lights collection ======
    private static List<CameraInfoBin> CollectCameras()
    {
        var list = new List<CameraInfoBin>();
        var arr = GameObject.FindObjectsByType<Camera>(FindObjectsInactive.Exclude, FindObjectsSortMode.None);
        foreach (var cam in arr)
        {
            if (!cam || !cam.enabled) continue;
            var t = cam.transform;
            Vector3 e = t.rotation.eulerAngles;
            e.x = Wrap180(e.x); e.y = Wrap180(e.y); e.z = Wrap180(e.z);

            list.Add(new CameraInfoBin
            {
                name = cam.name,
                position = t.position,
                rotationDeg = e,
                forward = t.forward,
                projection = cam.orthographic ? "Orthographic" : "Perspective",
                fov = cam.orthographic ? 0f : cam.fieldOfView,
                orthoSize = cam.orthographic ? cam.orthographicSize : 0f,
                nearClip = cam.nearClipPlane,
                farClip = cam.farClipPlane,
                aspect = cam.aspect
            });
        }
        return list;
    }

    private static List<LightInfoBin> CollectLights()
    {
        var list = new List<LightInfoBin>();
        var arr = GameObject.FindObjectsByType<Light>(FindObjectsInactive.Exclude, FindObjectsSortMode.None);
        foreach (var l in arr)
        {
            if (!l || !l.enabled) continue;
            var t = l.transform;
            Vector3 e = t.rotation.eulerAngles;
            e.x = Wrap180(e.x); e.y = Wrap180(e.y); e.z = Wrap180(e.z);

            string type = l.type.ToString();
            if (type == "Directional") type = "Sun";

            list.Add(new LightInfoBin
            {
                name = l.name,
                type = type,
                position = t.position,
                rotationDeg = e,
                direction = t.forward,
                intensity = l.intensity,
                color = l.color,
                range = (l.type == LightType.Point || l.type == LightType.Spot) ? l.range : 0f,
                spotAngle = (l.type == LightType.Spot) ? l.spotAngle : 0f,
                shadows = l.shadows != LightShadows.None,
                shadowStrength = l.shadowStrength
            });
        }
        return list;
    }

    private static float Wrap180(float a) => (a > 180f) ? a - 360f : a;

    private static byte ToLightTypeByte(string t)
    {
        switch (t)
        {
            case "Sun": return 0;
            case "Point": return 1;
            case "Spot": return 2;
            case "Area": return 3;
        }
        return 1;
    }

    private static string SaveMaterialTextureProp(Material mat, string propName, string texturesDir, string basename)
    {
        if (!mat || !mat.HasProperty(propName)) return null;
        var tex = mat.GetTexture(propName) as Texture2D;
        if (!tex) return null;

        string safe = MakeSafeFileName($"{basename}_{propName}");
        string outPathBase = Path.Combine(texturesDir, $"{safe}.png");

        string copied = TryCopyImportedTextureAsset(tex, outPathBase);
        if (!string.IsNullOrEmpty(copied)) return copied;

        Texture2D readable = MakeTextureReadable(tex);
        if (!readable) return null;
        File.WriteAllBytes(outPathBase, readable.EncodeToPNG());
        if (readable != tex) UnityEngine.Object.DestroyImmediate(readable);
        return outPathBase;
    }


    // ====== Texture saving (same behavior as your exporter) ======
    private static string SaveMaterialTexture(Material[] materials, int submeshIndex, string texturesDir, string basename)
    {
        Texture tex = null;
        if (materials != null && submeshIndex < materials.Length && materials[submeshIndex] != null)
        {
            var mat = materials[submeshIndex];
            tex = TryGetFirstTexture(mat, COMMON_ALBEDO_TEX_PROPS);
        }
        if (tex == null) return null;

        var src2D = tex as Texture2D;
        string safe = MakeSafeFileName(basename);
        string outPathBase = Path.Combine(texturesDir, $"{safe}.png");

        // Try fast copy from asset (Editor only). In builds this returns null.
        string copied = TryCopyImportedTextureAsset(src2D, outPathBase);
        if (!string.IsNullOrEmpty(copied)) return copied;

        // GPU readback path (works in builds)
        Texture2D readable = MakeTextureReadable(tex);
        if (readable == null) return null;

        File.WriteAllBytes(outPathBase, readable.EncodeToPNG());
        if (readable != src2D) UnityEngine.Object.Destroy(readable); // Destroy (not DestroyImmediate) for runtime
        return outPathBase;
    }

    private static string MakeSafeFileName(string name)
    {
        foreach (var c in Path.GetInvalidFileNameChars()) name = name.Replace(c, '_');
        return name;
    }

  
    private static Texture2D MakeTextureReadable(Texture tex)
    {
        int w = tex.width, h = tex.height;
        var prev = RenderTexture.active;
        var rt = RenderTexture.GetTemporary(w, h, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
        try
        {
            Graphics.Blit(tex, rt);
            RenderTexture.active = rt;
            var t2d = new Texture2D(w, h, TextureFormat.RGBA32, false, false);
            t2d.ReadPixels(new Rect(0, 0, w, h), 0, 0);
            t2d.Apply(false, false);
            return t2d;
        }
        catch { return null; }
        finally
        {
            RenderTexture.active = prev;
            RenderTexture.ReleaseTemporary(rt);
        }
    }

    private static string TryCopyImportedTextureAsset(Texture2D tex, string targetPath)
    {
#if UNITY_EDITOR
        if (tex == null) return null;
        string assetPath = UnityEditor.AssetDatabase.GetAssetPath(tex);
        if (string.IsNullOrEmpty(assetPath) || assetPath.StartsWith("Library/")) return null;

        try
        {
            var absSrc = Path.GetFullPath(Path.Combine(Application.dataPath, "..", assetPath));
            var final = Path.ChangeExtension(targetPath, Path.GetExtension(absSrc));
            Directory.CreateDirectory(Path.GetDirectoryName(final));
            File.Copy(absSrc, final, true);
            return final;
        }
        catch (Exception e)
        {
            Debug.LogWarning($"Texture copy failed: {e.Message}");
            return null;
        }
#else
    return null;
#endif
    }

    // ====== Binary helpers ======
    private static void WriteString(BinaryWriter bw, string s)
    {
        var bytes = System.Text.Encoding.UTF8.GetBytes(s ?? "");
        if (bytes.Length > UInt16.MaxValue) throw new Exception("String too long.");
        bw.Write((UInt16)bytes.Length);
        bw.Write(bytes);
    }
    private static void WriteVec3(BinaryWriter bw, Vector3 v) { bw.Write(v.x); bw.Write(v.y); bw.Write(v.z); }

}
