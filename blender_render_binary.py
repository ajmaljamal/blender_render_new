import bpy
import sys
import os
import math
import struct
from mathutils import Vector, Euler

argv = sys.argv
argv = argv[argv.index("--") + 1:] if "--" in argv else []

NORMAL_PUSH = 0.01

def argv_has_flag(name):
    return any(a.strip().lower() == f"--{name}" for a in argv[2:])

def parse_resolution_from_argv(args, default=(1280, 720)):
    w, h = default
    tail = args[2:]  # after SCENE_FILE and OUTPUT_PATH

    # Allow --width=, --height=
    for a in tail:
        al = a.lower()
        if al.startswith("--width="):
            try: w = int(al.split("=", 1)[1])
            except: pass
        elif al.startswith("--height="):
            try: h = int(al.split("=", 1)[1])
            except: pass

    # Allow --res=WxH and plain "WxH"
    for a in tail:
        al = a.lower()
        if al.startswith("--res="):
            al = al.split("=", 1)[1]
        if "x" in al:
            try:
                w2, h2 = al.lower().split("x", 1)
                w, h = int(w2), int(h2)
                return w, h
            except:
                pass

    # Allow trailing two integers "... 1920 1080"
    if len(tail) >= 2 and tail[-2].isdigit() and tail[-1].isdigit():
        w, h = int(tail[-2]), int(tail[-1])

    return w, h

def parse_env_from_argv(args):
    env_path = None
    env_light_strength = 1.0   # how strong the env light is for GI
    env_camera_strength = 1.0  # how bright the background looks to the camera
    env_rot_deg = 0.0          # rotate the HDRI around Z to aim the “sun”/bright spot

    tail = args[2:]  # after SCENE_FILE and OUTPUT_PATH
    for a in tail:
        al = a.strip()
        if al.startswith("--env="):
            env_path = al.split("=", 1)[1]
        elif al.startswith("--env-strength="):
            try: env_light_strength = float(al.split("=", 1)[1])
            except: pass
        elif al.startswith("--env-cam-strength="):
            try: env_camera_strength = float(al.split("=", 1)[1])
            except: pass
        elif al.startswith("--env-rot=") or al.startswith("--env-rot-deg="):
            try: env_rot_deg = float(al.split("=", 1)[1])
            except: pass

    return env_path, env_light_strength, env_camera_strength, env_rot_deg

SCENE_FILE = os.path.abspath(argv[0])
OUTPUT_PATH = os.path.abspath(argv[1]) if len(argv) > 1 else os.path.join(os.path.dirname(SCENE_FILE), "render.png")
RES_W, RES_H = parse_resolution_from_argv(argv)
ENV_PATH, ENV_LIGHT_STRENGTH, ENV_CAM_STRENGTH, ENV_ROT_DEG = parse_env_from_argv(argv)

# ========= Config handling =========
def parse_config_path_from_argv(args):
    """
    Optional CLI: --config=/path/to/render_config.json
    If not provided, default to 'render_config.json' next to this script.
    """
    tail = args[2:]  # after SCENE_FILE and OUTPUT_PATH
    for a in tail:
        al = a.strip()
        if al.startswith("--config="):
            return al.split("=", 1)[1]
    # default: render_config.json next to this script
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(script_dir, "render_config.json")


CONFIG_DEFAULTS = {
    # 0.0 = pure white sun, 1.0 = warm/yellowish sun
    "sun_warmth": 1.0,

    # Color management
    "filmic": True,                    # True = Filmic, False = Standard
    "filmic_look": "High Contrast",
    "exposure": 0.0,
    "gamma": 1.0
}

def load_config(args):
    path = parse_config_path_from_argv(args)
    cfg = dict(CONFIG_DEFAULTS)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            cfg.update(data or {})
            print(f"[CONFIG] Loaded render config from: {path}")
        except Exception as ex:
            print(f"[CONFIG] Failed to read {path}: {ex}")
    else:
        print(f"[CONFIG] No config file found, using defaults: {path}")
    return cfg

CONFIG = load_config(argv)

# ========= Settings you can tweak (kept from your original) =========
USE_CYCLES = True
DEVICE = "CPU"  # "CPU" or "GPU"
UNITY_TO_BLENDER_AXES = True  # convert Unity->Blender axes
FLIP_V = False                  # Unity textures often need V flip
SMOOTH_SHADING = True

# NEW: global unit scale (Unity units -> Blender units)
SCALE = 0.1

# NEW: map Unity intensity to Cycles energy (empirical, tweak as needed)
LIGHT_INTENSITY_SCALE = {
    'SUN':   5.0,    # Unity 1.0 sun ≈ Cycles sun energy 5
    'POINT': 1000.0, # Unity 1.0 point ≈ ~1000 W in Cycles
    'SPOT':  1000.0, # Similar to point; spot cone concentrates light
    'AREA':  500.0,
}

# ========= Helpers (kept compatible with your previous logic) =========
def unity_to_blender_tuple_pos(x, y, z):
    """Axis remap + SCALE for positions (meshes, cameras, lights)."""
    if not UNITY_TO_BLENDER_AXES:
        return (x * SCALE, y * SCALE, z * SCALE)
    return (x * SCALE, z * SCALE, y * SCALE)

def unity_to_blender_tuple_dir(x, y, z):
    """Axis remap ONLY for directions (no scale)."""
    if not UNITY_TO_BLENDER_AXES:
        return (x, y, z)
    return (x, z, y)

def unity_to_blender_tuple(x, y, z):
    # Your original code uses (x, z, y) mapping
    if not UNITY_TO_BLENDER_AXES:
        return (x, y, z)
    return (x, z, y)

def unity_to_blender_pos_dict(v):
    # Use the *position* helper (scaled)
    return unity_to_blender_tuple_pos(v["x"], v["y"], v["z"])

def unity_to_blender_rot(rot):
    # unchanged
    rx = 90 - rot["x"]
    ry = -rot["z"]
    rz = -rot["y"]
    return Euler((math.radians(rx), math.radians(ry), math.radians(rz)), 'XYZ')

def apply_color_management_from_config():
    sce = bpy.context.scene
    view = sce.view_settings

    if CONFIG.get("filmic", True):
        view.view_transform = "Filmic"
    else:
        view.view_transform = "Standard"

    look = CONFIG.get("filmic_look")
    if isinstance(look, str) and look:
        # e.g. "None", "Base Contrast", "Medium High Contrast"
        view.look = look

    view.exposure = float(CONFIG.get("exposure", 0.0))
    view.gamma = float(CONFIG.get("gamma", 1.0))


def get_sun_color_from_config():
    """
    Returns an RGB tuple for sun color based on sun_warmth.
    0.0 = white, 1.0 = warm/yellowish.
    """
    w = float(CONFIG.get("sun_warmth", 0.6))
    # clamp 0..1
    w = max(0.0, min(1.0, w))

    neutral = (1.0, 1.0, 1.0)
    # warm    = (1.0, 0.9, 0.75)  # mild golden sun
    warm = (1.0, 0.82, 0.45)  # deeper yellow

    print("sun_warmth")
    print(w)

    r = neutral[0] * (1.0 - w) + warm[0] * w
    g = neutral[1] * (1.0 - w) + warm[1] * w
    b = neutral[2] * (1.0 - w) + warm[2] * w
    return (r, g, b)


def ensure_scene_clean():
    bpy.ops.wm.read_factory_settings(use_empty=True)

def configure_render(output_path, res_w=1280, res_h=720):
    sce = bpy.context.scene
    if USE_CYCLES:
        sce.render.engine = 'CYCLES'
        sce.cycles.device = DEVICE
        sce.cycles.samples = 64
        sce.cycles.max_bounces = 16
        sce.cycles.diffuse_bounces = 8
        sce.cycles.glossy_bounces = 8
        sce.cycles.transmission_bounces = 8
        sce.cycles.transparent_max_bounces = 16
        sce.cycles.use_denoising = True
    else:
        sce.render.engine = 'BLENDER_EEVEE'

    sce.render.image_settings.file_format = 'PNG'
    sce.render.resolution_x = int(res_w)
    sce.render.resolution_y = int(res_h)
    sce.render.resolution_percentage = 100
    sce.render.filepath = output_path

    # NEW: color management from config (Filmic, look, exposure, gamma)
    apply_color_management_from_config()


# ========= Binary reader for .scnbin =========
def _read_u8(f):  return f.read(1)[0]
def _read_u16(f): return int.from_bytes(f.read(2), 'little')
def _read_u32(f): return int.from_bytes(f.read(4), 'little')
def _read_f32(f): return struct.unpack('<f', f.read(4))[0]

def _read_str(f):
    n = _read_u16(f)
    if n == 0: return ""
    return f.read(n).decode('utf-8')

def _is_gzip(path):
    with open(path, 'rb') as rf:
        h = rf.read(2)
    return len(h) == 2 and h[0] == 0x1F and h[1] == 0x8B

def _open_maybe_gzip(path):
    if _is_gzip(path):
        import gzip
        return gzip.open(path, 'rb')
    return open(path, 'rb')

def disable_world_emission_and_neutral_tone():
    # World emits light by default; set it to 0 so lamps matter.
    world = bpy.context.scene.world or bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    bg = nt.nodes.get("Background") or nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 0.0  # no ambient light

    # Optional: make color management neutral so intensity changes are obvious
    # view = bpy.context.scene.view_settings
    # view.view_transform = 'Filmic'
    # view.look = 'High Contrast'
    # view.exposure = -1.0
    # view.look = 'Medium High Contrast'
    # view.exposure = 0.0
    # view.gamma = 1.0

def setup_world_sky():
    world = bpy.context.scene.world or bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    bg = nt.nodes.get("Background") or nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 2.0   # brighter sky
    bg.inputs["Color"].default_value = (0.9, 0.9, 1.0, 1.0)  # bluish daylight

def setup_world_sky_nishita(light_strength=0.25, camera_strength=1.0, sun_dir=None):
    # Build:  [Background(light_strength)] ---\
    #         [Background(camera_strength)] --- Mix( Is Camera Ray ) --> World Output
    # Color for both backgrounds comes from a Nishita Sky node.
    world = bpy.context.scene.world or bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg_light = nt.nodes.new("ShaderNodeBackground")
    bg_cam   = nt.nodes.new("ShaderNodeBackground")
    sky      = nt.nodes.new("ShaderNodeTexSky")
    sky.sky_type = 'NISHITA'
    sky.sun_disc = False   # <-- add this line

    # Optional warm tone by tweaking sun_disc color slightly (subtle) and strength ratio
    bg_light.inputs["Strength"].default_value = light_strength
    bg_cam.inputs["Strength"].default_value   = camera_strength

    # If we know a sun direction, point the sky model the same way
    if sun_dir is not None:
        # sun_dir should be a normalized Vector in Blender space pointing FROM sun TO scene
        sky.sun_direction = sun_dir

    mix = nt.nodes.new("ShaderNodeMixShader")
    lightpath = nt.nodes.new("ShaderNodeLightPath")
    nt.links.new(lightpath.outputs["Is Camera Ray"], mix.inputs["Fac"])

    # Same sky color drives both visible bg and lighting bg
    nt.links.new(sky.outputs["Color"], bg_light.inputs["Color"])
    nt.links.new(sky.outputs["Color"], bg_cam.inputs["Color"])
    nt.links.new(bg_light.outputs["Background"], mix.inputs[1])
    nt.links.new(bg_cam.outputs["Background"],   mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])

def setup_world_env_hdri(env_path, light_strength=1.0, camera_strength=1.0, rot_deg=0.0):
    """
    Environment map lighting + visible background, with separate strengths for GI vs camera.
    rot_deg rotates the HDRI around Z (yaw) to aim the brightest part where you want.
    """
    if not os.path.exists(env_path):
        print(f"[WARN] --env path not found: {env_path}")
        return setup_world_sky_nishita(light_strength=0.25, camera_strength=1.0)

    world = bpy.context.scene.world or bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputWorld")

    # Two Backgrounds so we can control GI vs visible separately
    bg_light = nt.nodes.new("ShaderNodeBackground")
    bg_cam   = nt.nodes.new("ShaderNodeBackground")
    bg_light.inputs["Strength"].default_value = light_strength
    bg_cam.inputs["Strength"].default_value   = camera_strength

    # Environment map
    env_tex = nt.nodes.new("ShaderNodeTexEnvironment")
    env_tex.image = bpy.data.images.load(env_path)

    # Mapping for rotation
    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.inputs["Rotation"].default_value[2] = math.radians(rot_deg)

    texcoord = nt.nodes.new("ShaderNodeTexCoord")

    # Mix (Is Camera Ray) to show a different strength to camera
    mix = nt.nodes.new("ShaderNodeMixShader")
    lightpath = nt.nodes.new("ShaderNodeLightPath")
    nt.links.new(lightpath.outputs["Is Camera Ray"], mix.inputs["Fac"])

    # Wire up vector → env
    nt.links.new(texcoord.outputs["Generated"], mapping.inputs["Vector"])
    nt.links.new(mapping.outputs["Vector"], env_tex.inputs["Vector"])

    # Same env color drives both backgrounds
    nt.links.new(env_tex.outputs["Color"], bg_light.inputs["Color"])
    nt.links.new(env_tex.outputs["Color"], bg_cam.inputs["Color"])

    # Mix and output
    nt.links.new(bg_light.outputs["Background"], mix.inputs[1])
    nt.links.new(bg_cam.outputs["Background"],   mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])





def load_scene_binary(path):
    items = []
    cameras = []
    lights = []

    with _open_maybe_gzip(path) as f:
        magic = f.read(4)
        if magic != b'SCNB':
            raise RuntimeError("Not a SCNB file (magic mismatch).")
        version = _read_u16(f)  # = 1
        _has_item_color = version >= 2
        _header_flags = _read_u8(f)  # bit0 may indicate gzip in writer (hint only)

        item_count  = _read_u32(f)
        camera_count= _read_u32(f)
        light_count = _read_u32(f)

        # Optional: project flags block (version >= 6)
        # bit0 -> is_night_mode
        night_flags = 0
        if version >= 6:
            night_flags = _read_u8(f)

        # ---- Items (meshes) ----
        for _ in range(item_count):
            name = _read_str(f)
            tex_rel = _read_str(f)
            flags = _read_u8(f)

            if _has_item_color:
                baseColor = (_read_f32(f), _read_f32(f), _read_f32(f), _read_f32(f))
            else:
                baseColor = (1.0, 1.0, 1.0, 1.0)

            # NEW (version >=3)
            metallic = 0.0
            smoothness = 0.5
            pbrTexRel = ""
            pbrFlags = 0
            if version >= 3:
                metallic = _read_f32(f)
                smoothness = _read_f32(f)
                pbrTexRel = _read_str(f)
                pbrFlags = _read_u8(f)



            albedoST = (1.0, 1.0, 0.0, 0.0)
            pbrST    = (1.0, 1.0, 0.0, 0.0)
            if version >= 4:
                albedoST = (_read_f32(f), _read_f32(f), _read_f32(f), _read_f32(f))
                pbrST    = (_read_f32(f), _read_f32(f), _read_f32(f), _read_f32(f))

            emissiveFlags = 0
            emCol = (0.0, 0.0, 0.0, 1.0)
            emStrength = 0.0
            emTexRel = ""

            if version >= 5:
                emissiveFlags = _read_u8(f)
                emCol = (_read_f32(f), _read_f32(f), _read_f32(f), _read_f32(f))
                emStrength = _read_f32(f)
                emTexRel = _read_str(f)

            quantized = (flags & 1) != 0
            has_uv    = (flags & 2) != 0
            idx32     = (flags & 4) != 0

            # Quantization params
            if quantized:
                posMin = (_read_f32(f), _read_f32(f), _read_f32(f))
                posExt = (_read_f32(f), _read_f32(f), _read_f32(f))
                if has_uv:
                    uvMin = (_read_f32(f), _read_f32(f))
                    uvExt = (_read_f32(f), _read_f32(f))

            vcount = _read_u32(f)

            # Positions
            positions = []
            if quantized:
                # read Int16 triplets and dequantize to float
                raw = f.read(2 * 3 * vcount)
                it = struct.iter_unpack('<hhh', raw)
                inv = (
                    (1.0/32767.0) * posExt[0],
                    (1.0/32767.0) * posExt[1],
                    (1.0/32767.0) * posExt[2],
                )
                for (qx, qy, qz) in it:
                    x = posMin[0] + qx * inv[0]
                    y = posMin[1] + qy * inv[1]
                    z = posMin[2] + qz * inv[2]
                    positions.append((x, y, z))
            else:
                raw = f.read(4 * 3 * vcount)
                it = struct.iter_unpack('<fff', raw)
                positions = [t for t in it]

            # UVs
            uvs = None
            if has_uv:
                if quantized:
                    raw = f.read(2 * 2 * vcount)
                    it = struct.iter_unpack('<hh', raw)
                    invu = (1.0/32767.0) * uvExt[0]
                    invv = (1.0/32767.0) * uvExt[1]
                    uvs = []
                    for (qu, qv) in it:
                        u = uvMin[0] + qu * invu
                        v = uvMin[1] + qv * invv
                        uvs.append((u, v))
                else:
                    raw = f.read(4 * 2 * vcount)
                    it = struct.iter_unpack('<ff', raw)
                    uvs = [t for t in it]

            icount = _read_u32(f)
            if idx32:
                raw = f.read(4 * icount)
                indices = list(struct.iter_unpack('<I', raw))
                indices = [i[0] for i in indices]
            else:
                raw = f.read(2 * icount)
                indices = list(struct.iter_unpack('<H', raw))
                indices = [i[0] for i in indices]

            items.append({
                "name": name,
                "texture": tex_rel if tex_rel else None,
                "positions": positions,
                "uvs": uvs,
                "indices": indices,
                "baseColor": baseColor,  # NEW.
                "metallic": metallic,
                "smoothness": smoothness,
                "pbrTexRel": pbrTexRel if pbrTexRel else None,
                "pbrFlags": pbrFlags,
                "albedoST": albedoST,
                "pbrST":    pbrST,
                "emissiveFlags": emissiveFlags,
                "emissionColor": emCol,
                "emissionStrength": emStrength,
                "emissionTexRel": emTexRel if emTexRel else None,
            })

        # ---- Cameras ----
        for _ in range(camera_count):
            name = _read_str(f)
            pos = (_read_f32(f), _read_f32(f), _read_f32(f))
            rot = (_read_f32(f), _read_f32(f), _read_f32(f))  # degrees
            fwd = (_read_f32(f), _read_f32(f), _read_f32(f))
            proj_byte = _read_u8(f)  # 0=Perspective,1=Orthographic
            fov = _read_f32(f)
            ortho_size = _read_f32(f)
            near = _read_f32(f)
            far  = _read_f32(f)
            aspect = _read_f32(f)
            cameras.append({
                "name": name,
                "position": {"x": pos[0], "y": pos[1], "z": pos[2]},
                "rotation": {"x": rot[0], "y": rot[1], "z": rot[2]},
                "projection": "ORTHO" if proj_byte == 1 else "PERSP",
                "fov": fov,
                "orthoSize": ortho_size,
                "near": near,
                "far": far,
                "aspect": aspect
            })

        # ---- Lights ----
        for _ in range(light_count):
            name = _read_str(f)
            ltype = _read_u8(f)  # 0 Sun, 1 Point, 2 Spot, 3 Area
            pos = (_read_f32(f), _read_f32(f), _read_f32(f))
            rot = (_read_f32(f), _read_f32(f), _read_f32(f))
            direction = (_read_f32(f), _read_f32(f), _read_f32(f))
            intensity = _read_f32(f)
            color = (_read_f32(f), _read_f32(f), _read_f32(f), _read_f32(f))
            rng = _read_f32(f)
            spot = _read_f32(f)
            shadows = _read_u8(f) != 0
            shad_str = _read_f32(f)
            lights.append({
                "name": name,
                "type": ltype,
                "position": {"x": pos[0], "y": pos[1], "z": pos[2]},
                "rotation": {"x": rot[0], "y": rot[1], "z": rot[2]},
                "direction": {"x": direction[0], "y": direction[1], "z": direction[2]},
                "intensity": intensity,
                "color": color,
                "range": rng,
                "spotAngle": spot,
                "shadows": shadows,
                "shadowStrength": shad_str
            })

    return {
        "items": items, 
        "cameras": cameras, 
        "lights": lights,
        "project": {
            "is_night_mode": (night_flags & 1) != 0
        }
    }

# ========= Backface culling =============
def create_one_sided_material(material):
    # Create a new material or get an existing one
 
    # Enable nodes for the material
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    
    # Clear existing nodes
    nodes.clear()
    
    # Create necessary nodes
    principled_bsdf = nodes.new(type='ShaderNodeBsdfPrincipled')
    principled_bsdf.location = (-400, 0)
    
    transparent_bsdf = nodes.new(type='ShaderNodeBsdfTransparent')
    transparent_bsdf.location = (-400, -200)
    
    mix_shader = nodes.new(type='ShaderNodeMixShader')
    mix_shader.location = (-200, -100)
    
    geometry = nodes.new(type='ShaderNodeNewGeometry')
    geometry.location = (-600, 100)
    
    material_output = nodes.new(type='ShaderNodeOutputMaterial')
    material_output.location = (0, 0)
    
    # Link nodes
    links.new(principled_bsdf.outputs['BSDF'], mix_shader.inputs[2])
    links.new(transparent_bsdf.outputs['BSDF'], mix_shader.inputs[1])
    links.new(geometry.outputs['Backfacing'], mix_shader.inputs['Fac'])
    links.new(mix_shader.outputs['Shader'], material_output.inputs['Surface'])
    
    # Set principled BSDF properties (optional)
    principled_bsdf.inputs['Base Color'].default_value = (0.8, 0.2, 0.2, 1) # Red color
    principled_bsdf.inputs['Roughness'].default_value = 0.4
    

def make_one_sided_material(material, engine='CYCLES'):
    """
    Make a material render one-sided.
      - EEVEE: enable material backface culling.
      - CYCLES: backfaces become Transparent via node mix on Geometry.Backfacing.
    """
    if not material:
        print("Error: Material is None.")
        return

    eng = engine.upper().strip()
    if eng not in ('EEVEE', 'CYCLES'):
        print("Error: Invalid engine. Use 'EEVEE' or 'CYCLES'.")
        return

    # --- EEVEE: just use backface culling ---
    if eng == 'EEVEE':
        material.use_nodes = True
        material.use_backface_culling = True
        # Ensure alpha is respected in viewport if needed
        if getattr(material, "blend_method", None) is not None:
            material.blend_method = 'CLIP'  # or 'BLEND'/'HASHED' depending on your pipeline
        print(f"✅ '{material.name}': one-sided via EEVEE backface culling.")
        return

    # --- CYCLES: node-based backface -> Transparent mix ---
    material.use_nodes = True
    nt = material.node_tree
    nodes = nt.nodes
    links = nt.links

    # Ensure there is a Material Output
    out = next((n for n in nodes if n.type == 'OUTPUT_MATERIAL'), None)
    if out is None:
        out = nodes.new('ShaderNodeOutputMaterial')

    # Find the current shader feeding the Output.Surface (if any)
    surface_in = out.inputs.get('Surface')
    current_shader_link = surface_in.links[0] if surface_in and surface_in.links else None

    # Resolve the "main shader" (usually Principled BSDF). If missing, create one.
    if current_shader_link:
        main_shader_node = current_shader_link.from_node
        main_shader_socket = current_shader_link.from_socket
    else:
        # Try to find an existing Principled
        principled = next((n for n in nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if principled is None:
            principled = nodes.new('ShaderNodeBsdfPrincipled')
        main_shader_node = principled
        main_shader_socket = principled.outputs.get('BSDF')

    # Reuse or create the helper nodes (avoid duplicates if re-run)
    def get_or_new(idname, label):
        n = next((n for n in nodes if n.label == label), None)
        return n if n else nodes.new(idname)

    geo = get_or_new('ShaderNodeNewGeometry', 'OneSided_Geometry')
    geo.label = 'OneSided_Geometry'

    transparent = get_or_new('ShaderNodeBsdfTransparent', 'OneSided_Transparent')
    transparent.label = 'OneSided_Transparent'

    mix = get_or_new('ShaderNodeMixShader', 'OneSided_Mix')
    mix.label = 'OneSided_Mix'

    # If there was a previous connection into Output.Surface, remove it
    if current_shader_link:
        links.remove(current_shader_link)

    # Make the required connections:
    # Fac <- Geometry.Backfacing
    if not mix.inputs['Fac'].is_linked:
        links.new(geo.outputs['Backfacing'], mix.inputs['Fac'])
    # Shader[1] <- Transparent BSDF
    if not mix.inputs[1].is_linked:
        links.new(transparent.outputs['BSDF'], mix.inputs[1])
    # Shader[2] <- Main shader (Principled or whatever was connected)
    # (If something already linked there but from a different node, replace it)
    if mix.inputs[2].is_linked:
        for l in list(mix.inputs[2].links):
            links.remove(l)
    links.new(main_shader_socket, mix.inputs[2])
    # Output.Surface <- Mix
    if surface_in.is_linked:
        for l in list(surface_in.links):
            links.remove(l)
    links.new(mix.outputs['Shader'], surface_in)

    # For transparent backfaces to display correctly in viewport, set blend method.
    if getattr(material, "blend_method", None) is not None:
        material.blend_method = 'BLEND'  # Cycles render is fine; this helps viewport display

    print(f"✅ '{material.name}': one-sided via CYCLES node setup.")

# ========= Builders (from binary data) =========
def _is_glass_alpha(a: float) -> bool:
    # treat any alpha strictly between 0 and 1 as "glass"
    return (a is not None) and (a < 0.999) and (a > 0.001)

def build_mesh_item_bin(item, base_dir):
    name = item["name"]
    positions = item["positions"]      # list of (x,y,z)
    uvs       = item["uvs"]            # list of (u,v) or None
    indices   = item["indices"]        # flat triangle indices
    tex_rel   = item["texture"]

    # Create mesh + object
    mesh = bpy.data.meshes.new(name + "_Mesh")
    obj  = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)

    # Small random offset to reduce z-fighting between coplanar meshes
    # import random
    # epsilon = 0.00001  # 0.5 mm if your scale=0.1 (you can tweak)
    # obj.location.x += random.uniform(-epsilon, epsilon)
    # obj.location.y += random.uniform(-epsilon, epsilon)
    # obj.location.z += random.uniform(-epsilon, epsilon)

    # ---- geometry ----
    verts = [unity_to_blender_tuple_pos(x, y, z) for (x, y, z) in positions]

    # faces: indices are triangles
    # if len(indices) % 3 != 0:
    #     raise RuntimeError("Index buffer is not a multiple of 3.")
    # faces = [(indices[i], indices[i+1], indices[i+2]) for i in range(0, len(indices), 3)]

    # faces: indices are triangles
    if len(indices) % 3 != 0:
        raise RuntimeError("Index buffer is not a multiple of 3.")

    faces = []
    for i in range(0, len(indices), 3):
        a, b, c = indices[i], indices[i+1], indices[i+2]
        # Axis remap (Unity → Blender) swaps Y/Z, which flips handedness.
        # Fix by reversing winding so normals face outward.
        if UNITY_TO_BLENDER_AXES:
            faces.append((a, c, b))   # FLIPPED
        else:
            faces.append((a, b, c))

    # faces = []
    # for i in range(0, len(indices), 3):
    #     a, b, c = indices[i], indices[i+1], indices[i+2]
    #     # Unity (left-handed) -> Blender (right-handed) with axis swap needs winding fix
    #     if UNITY_TO_BLENDER_AXES:
    #         faces.append((a, c, b))  # flip winding
    #     else:
    #         faces.append((a, b, c))

    mesh.from_pydata(verts, [], faces)
    mesh.validate(verbose=False)
    mesh.update(calc_edges=True, calc_edges_loose=True)

    # --- Imported normals support (Blender 4.1+; no auto_smooth switch needed) ---
    loop_normals = None

    # --- NEW: compute vertex normals and push along them to avoid coplanar z-fighting
    if NORMAL_PUSH != 0.0:
        mesh.update()  # ensure latest topology
        use_imported = (loop_normals is not None)
        if use_imported:
            # Move each vertex along the average of its attached loop normals
            accum = [Vector((0.0, 0.0, 0.0)) for _ in mesh.vertices]
            counts = [0] * len(mesh.vertices)
            for li, loop in enumerate(mesh.loops):
                accum[loop.vertex_index] += Vector(loop_normals[li])
                counts[loop.vertex_index] += 1
            for vi, v in enumerate(mesh.vertices):
                if counts[vi] > 0:
                    n = (accum[vi] / counts[vi]).normalized()
                    v.co += n * NORMAL_PUSH
        else:
            # fallback to Blender-computed normals
            for v in mesh.vertices:
                n = v.normal
                if n.length > 1e-9:
                    v.co += n.normalized() * NORMAL_PUSH
        mesh.update()

    # ---- UVs ----
    if uvs:
        if not mesh.uv_layers:
            mesh.uv_layers.new(name="UVMap")
        uv_layer = mesh.uv_layers.active.data
        # UVs are per-vertex; assign per-loop using loop.vertex_index
        for li, loop in enumerate(mesh.loops):
            u, v = uvs[loop.vertex_index]
            if FLIP_V:
                v = 1.0 - v
            uv_layer[li].uv = (u, v)

    # ---- material & texture ----
    # ---- material & texture & color ----
    mat = bpy.data.materials.new(name + "_Mat")
    mat.use_nodes = True
    # mat.use_backface_culling = True
    # mat.shadow_method = 'OPAQUE'
    # mat.blend_method = 'BLEND'

    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    out  = nt.nodes.get("Material Output")

    if bsdf:
        bsdf.inputs['Alpha'].default_value = 1.0

    # create_one_sided_material(mat)

    # make_one_sided_material(mat);

    met_scalar = float(item.get("metallic", 0.0))
    sm_scalar  = float(item.get("smoothness", 0.5))
    rough_scalar = max(0.0, min(1.0, 1.0 - sm_scalar))

    # Base color from exporter
    cr, cg, cb, ca = item.get("baseColor", (1.0, 1.0, 1.0, 1.0))

    # Decide: glass mode if 0 < alpha < 1
    glass_mode = _is_glass_alpha(ca)

    if glass_mode:
        # Build a transparent + glass stack
        out = nt.nodes.get("Material Output")
        if not out:
            out = nt.nodes.new("ShaderNodeOutputMaterial")

        # Remove any existing Surface links
        for link in list(nt.links):
            if link.to_node == out and link.to_socket.name == "Surface":
                nt.links.remove(link)

        # Create required nodes
        trans_bsdf = nt.nodes.new("ShaderNodeBsdfTransparent")

        # Ensure Principled BSDF exists
        glass_prin = None
        for n in nt.nodes:
            if n.bl_idname == "ShaderNodeBsdfPrincipled":
                glass_prin = n
                break
        if not glass_prin:
            glass_prin = nt.nodes.new("ShaderNodeBsdfPrincipled")

        mix_shader = nt.nodes.new("ShaderNodeMixShader")

        # Safely set glass parameters
        if "Base Color" in glass_prin.inputs:
            glass_prin.inputs["Base Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        if "Transmission" in glass_prin.inputs:
            glass_prin.inputs["Transmission"].default_value = 1.0
        if "Roughness" in glass_prin.inputs:
            sm_scalar = float(item.get("smoothness", 0.5))
            rough_from_smooth = max(0.0, min(1.0, 1.0 - sm_scalar))
            glass_prin.inputs["Roughness"].default_value = rough_from_smooth * 0.25
        if "IOR" in glass_prin.inputs:
            glass_prin.inputs["IOR"].default_value = 1.45
        if "Metallic" in glass_prin.inputs:
            glass_prin.inputs["Metallic"].default_value = 0.0

        # Mix Transparent and Glass by alpha
        mix_shader.inputs['Fac'].default_value = ca
        nt.links.new(trans_bsdf.outputs['BSDF'], mix_shader.inputs[1])
        nt.links.new(glass_prin.outputs['BSDF'],  mix_shader.inputs[2])
        nt.links.new(mix_shader.outputs['Shader'], out.inputs['Surface'])

        # Material transparency/shadow settings
        if hasattr(mat, "blend_method"):
            mat.blend_method = 'BLEND'
        if hasattr(mat, "shadow_method"):
            mat.shadow_method = 'HASHED'

        bsdf = glass_prin


    else:
        # --- NORMAL (OPAQUE) PIPELINE (your existing logic, compacted) ---
        tex_rel = item.get("texture", None)
        if tex_rel:
            tex_path = tex_rel
        else:
            tex_path = None

        if tex_path and os.path.exists(tex_path):
            tex_node = nt.nodes.new("ShaderNodeTexImage")
            tex_node.image = bpy.data.images.load(tex_path)

            uv_node = nt.nodes.new("ShaderNodeUVMap"); uv_node.from_instancer = False
            uv_node.uv_map = mesh.uv_layers[0].name if mesh.uv_layers else ""

            map_node = nt.nodes.new("ShaderNodeMapping")
            st = item.get("albedoST", (1,1,0,0))
            map_node.inputs["Scale"].default_value[0] = st[0]
            map_node.inputs["Scale"].default_value[1] = st[1]
            map_node.inputs["Location"].default_value[0] = st[2]
            map_node.inputs["Location"].default_value[1] = st[3]
            nt.links.new(uv_node.outputs["UV"], map_node.inputs["Vector"])
            nt.links.new(map_node.outputs["Vector"], tex_node.inputs["Vector"])

            rgb_node = nt.nodes.new("ShaderNodeRGB")
            rgb_node.outputs[0].default_value = (cr, cg, cb, 1.0)

            mix_node = nt.nodes.new("ShaderNodeMixRGB")
            mix_node.blend_type = 'MULTIPLY'
            mix_node.inputs['Fac'].default_value = 1.0

            nt.links.new(tex_node.outputs["Color"], mix_node.inputs['Color1'])
            nt.links.new(rgb_node.outputs["Color"], mix_node.inputs['Color2'])
            nt.links.new(mix_node.outputs['Color'], bsdf.inputs["Base Color"])

            if "Alpha" in tex_node.outputs and "Alpha" in bsdf.inputs:
                nt.links.new(tex_node.outputs["Alpha"], bsdf.inputs["Alpha"])
        else:
            bc = bsdf.inputs["Base Color"].default_value
            bc[0], bc[1], bc[2], bc[3] = cr, cg, cb, 1.0
            if "Alpha" in bsdf.inputs:
                bsdf.inputs["Alpha"].default_value = ca

        bsdf.inputs["Metallic"].default_value  = met_scalar
        bsdf.inputs["Roughness"].default_value = rough_scalar

    pbrTexRel = item.get("pbrTexRel", None)
    pbrFlags  = int(item.get("pbrFlags", 0)) if item.get("pbrFlags", None) is not None else 0

    if pbrTexRel:
        pbr_path = pbrTexRel if os.path.isabs(pbrTexRel) else os.path.join(base_dir, pbrTexRel)
        if os.path.exists(pbr_path):
            pbr_img = nt.nodes.new("ShaderNodeTexImage")
            pbr_img.image = bpy.data.images.load(pbr_path)

            # Separate RGBA for channel routing
            sep = nt.nodes.new("ShaderNodeSeparateRGB")
            nt.links.new(pbr_img.outputs["Color"], sep.inputs["Image"])

            # Invert node for converting Smoothness->Roughness when needed
            inv = nt.nodes.new("ShaderNodeInvert")

            if (pbrFlags & 2) != 0:
                # Texture is a Roughness map directly
                nt.links.new(pbr_img.outputs["Color"], bsdf.inputs["Roughness"])
            else:
                # Assume MetallicGloss (Unity Standard/URP): Smoothness in Alpha channel
                # Use RGB for Metallic (take R channel as a proxy; many packs store grayscale in R)
                nt.links.new(sep.outputs["R"], bsdf.inputs["Metallic"])

                # Smoothness (A) -> Invert -> Roughness
                # If the image has an Alpha socket exposed, prefer that. If not, use G as fallback.
                # Many MetallicGloss PNGs load with alpha; if not, consider Separate RGBA node instead.
                # Try using pbr_img.outputs["Alpha"] if available
                if "Alpha" in pbr_img.outputs:
                    nt.links.new(pbr_img.outputs["Alpha"], inv.inputs["Color"])
                else:
                    # Fallback to green as an approximation
                    nt.links.new(sep.outputs["G"], inv.inputs["Color"])

                nt.links.new(inv.outputs["Color"], bsdf.inputs["Roughness"])
    # Subtle defaults
    # bsdf.inputs["Roughness"].default_value = 0.45
    # if "Specular" in bsdf.inputs:
    #     bsdf.inputs["Specular"].default_value = 0.5

    # --- Emission hookup (if any) ---
    em_flags = int(item.get("emissiveFlags", 0) or 0)
    if (em_flags & 1) != 0:  # isEmissive
        er, eg, eb, ea = item.get("emissionColor", (1,1,1,1))
        estr = float(item.get("emissionStrength", 1.0))

        emit = nt.nodes.new("ShaderNodeEmission")
        emit.inputs["Color"].default_value = (er, eg, eb, 1.0)
        emit.inputs["Strength"].default_value = max(0.0, estr)

        # Optional emission texture
        em_tex_rel = item.get("emissionTexRel", None)
        used_em_tex = False
        if em_tex_rel:
            em_path =  em_tex_rel# em_tex_rel if os.path.isabs(em_tex_rel) else os.path.join(base_dir, em_tex_rel)
            if os.path.exists(em_path):
                em_tex = nt.nodes.new("ShaderNodeTexImage")
                em_tex.image = bpy.data.images.load(em_path)

                # if you want tiling later, insert Mapping/UV nodes here
                nt.links.new(em_tex.outputs["Color"], emit.inputs["Color"])
                used_em_tex = True

        # If no emission map but 'useAlbedoIfNoMap' set, reuse the albedo color chain
        if not used_em_tex and (em_flags & 2) != 0:
            # Try to reuse the color going into BSDF Base Color.
            # If you used mix_node earlier, connect its output; else connect BSDF Base Color directly.
            if 'mix_node' in locals():
                nt.links.new(mix_node.outputs["Color"], emit.inputs["Color"])
            else:
                # fallback: use the scalar base color already set on the BSDF
                pass

        # Combine BSDF and Emission, with optional 'source_invisible' behavior
        out = nt.nodes.get("Material Output")

        # Detect custom 'source_invisible' flag bit (we'll use bit 3 => value 8)
        is_source_invisible = (em_flags & 8) != 0

        if is_source_invisible:
            # GI sees BSDF + Emission; Camera sees BSDF only
            add_shader = nt.nodes.new("ShaderNodeAddShader")
            nt.links.new(bsdf.outputs["BSDF"], add_shader.inputs[0])
            nt.links.new(emit.outputs["Emission"], add_shader.inputs[1])

            mix = nt.nodes.new("ShaderNodeMixShader")
            lightpath = nt.nodes.new("ShaderNodeLightPath")
            nt.links.new(lightpath.outputs["Is Camera Ray"], mix.inputs["Fac"])

            # IMPORTANT: when Fac=1 (camera ray) -> take input[2]; when Fac=0 (non-camera) -> take input[1]
            # We want: camera -> BSDF only; GI -> (BSDF + Emission)
            nt.links.new(add_shader.outputs["Shader"], mix.inputs[1])  # used by GI rays (not camera)
            nt.links.new(bsdf.outputs["BSDF"],        mix.inputs[2])  # used by camera rays

            # Break old surface link and connect the mix
            for link in list(nt.links):
                if link.to_node == out and link.to_socket.name == "Surface":
                    nt.links.remove(link)
            nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
        else:
            # Normal visible emission
            add = nt.nodes.new("ShaderNodeAddShader")
            for link in list(nt.links):
                if link.to_node == out and link.to_socket.name == "Surface":
                    nt.links.remove(link)
            nt.links.new(bsdf.outputs["BSDF"], add.inputs[0])
            nt.links.new(emit.outputs["Emission"], add.inputs[1])
            nt.links.new(add.outputs["Shader"], out.inputs["Surface"])

    if len(obj.data.materials) == 0:
        obj.data.materials.append(mat)
    else:
        obj.data.materials[0] = mat


    # ---- shading ----
    if SMOOTH_SHADING and len(mesh.polygons):
        for p in mesh.polygons:
            p.use_smooth = True
    if hasattr(mesh, "use_auto_smooth"):
        mesh.use_auto_smooth = True
        mesh.auto_smooth_angle = 1.0472  # ~60°

    # Avoid z-fighting with geometry offset
# mat.blend_method = 'OPAQUE'
# mat.shadow_method = 'OPAQUE'
# bsdf.inputs['Displacement'].default_value = 0.0001
  

    return obj



def add_camera_from_bin(cam):
    loc = unity_to_blender_pos_dict(cam["position"])
    rot = unity_to_blender_rot(cam["rotation"])
    bpy.ops.object.camera_add(location=loc)
    bcam = bpy.context.object
    bcam.rotation_euler = rot

    if cam["projection"] == "ORTHO":
        bcam.data.type = 'ORTHO'
        aspect = float(cam.get("aspect", 1.7777778))
        ortho_size = float(cam.get("orthoSize", 5.0)) * SCALE  # scaled
        bcam.data.ortho_scale = 2.0 * ortho_size * aspect
    else:
        bcam.data.type = 'PERSP'
        fov_deg = float(cam.get("fov", 50.0))
        bcam.data.sensor_fit = 'VERTICAL'
        bcam.data.angle_y = math.radians(fov_deg)

    # Scale near/far to match the scaled world
    bcam.data.clip_start = max(0.001, float(cam.get("near", 0.01)) * SCALE)
    bcam.data.clip_end   = max(bcam.data.clip_start + 0.001, float(cam.get("far", 1000.0)) * SCALE)

    bpy.context.scene.camera = bcam



def add_lights_from_bin(lights):
    for l in lights:
        # Scaled position
        loc = unity_to_blender_pos_dict(l["position"])

        # Type map
        tmap = {0: 'SUN', 1: 'POINT', 2: 'SPOT', 3: 'AREA'}
        ltype = tmap.get(l["type"], 'POINT')

        bpy.ops.object.light_add(type=ltype, location=loc)
        lobj = bpy.context.object
        data = lobj.data

        # If this is a SUN, ensure soft shadows and reasonable defaults
        if ltype == 'SUN':
            # size of the sun disk in degrees; lower = sharper shadows
            if hasattr(data, "angle"):
                data.angle = math.radians(0.5)  # ~0.5° is a nice starting point
            # default to shadows ON for sun unless explicitly disabled in export
            data.use_shadow = bool(l.get("shadows", True))
            # mild warm sunlight
            # data.color = (1.0, 0.95, 0.9)
            # NEW: color from config
            data.color = get_sun_color_from_config()

        # Direction (axis remap, NO scale)
        fwd_u = l["direction"]
        fwd_b = Vector(unity_to_blender_tuple_dir(fwd_u["x"], fwd_u["y"], fwd_u["z"]))
        if fwd_b.length > 1e-6:
            fwd_b.normalize()
            quat = fwd_b.to_track_quat('-Z', 'Y')
            lobj.rotation_euler = quat.to_euler('XYZ')

        # Intensity unchanged (you can tune later if needed)
        u_int = float(l.get("intensity", 1.0))
        scale = LIGHT_INTENSITY_SCALE.get(ltype, 1000.0)
        data.energy = u_int * scale

        r, g, b, a = l.get("color", (1,1,1,1))
        if ltype != 'SUN':
            # keep Unity color for non-sun lights
            data.color = (r, g, b)

        if ltype in ('POINT', 'SPOT'):
            if hasattr(data, "cutoff_distance"):
                data.cutoff_distance = float(l.get("range", 25.0)) * SCALE  # scaled range

        if ltype == 'SPOT':
            data.spot_size = math.radians(l.get("spotAngle", 30.0))

        if ltype != 'SUN':
            data.use_shadow = bool(l.get("shadows", False))

def ensure_physical_sun(scene_lights):
    # Look for an imported SUN
    for obj in bpy.data.objects:
        if obj.type == 'LIGHT' and obj.data.type == 'SUN':
            # make sure its color follows config
            obj.data.color = get_sun_color_from_config()
            return obj

    # None? Create one with good defaults
    bpy.ops.object.light_add(type='SUN', location=(0, 0, 10))
    sun = bpy.context.object
    sun.data.energy = 3.0                    # works well with sky strength below
    if hasattr(sun.data, "angle"):
        sun.data.angle = math.radians(0.5)
    sun.data.color = get_sun_color_from_config()
    sun.data.use_shadow = True
    # Aim from above-right by default
    sun.rotation_euler = Euler((math.radians(50), 0.0, math.radians(130)), 'XYZ')
    return sun


def remove_all_sun_lights():
    to_remove = []
    for obj in bpy.data.objects:
        if obj.type == 'LIGHT' and getattr(obj.data, "type", None) == 'SUN':
            to_remove.append(obj)
    for obj in to_remove:
        bpy.data.objects.remove(obj, do_unlink=True)

def setup_world_night(dark_strength=0.05):
    # Simple dark-blue background, very dim to keep interiors dark unless lit.
    world = bpy.context.scene.world or bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg  = nt.nodes.new("ShaderNodeBackground")
    # Cool bluish night tint
    bg.inputs["Color"].default_value = (0.05, 0.08, 0.12, 1.0)
    bg.inputs["Strength"].default_value = float(dark_strength)
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

def add_moonlight(direction_euler=(50.0, 0.0, 130.0), energy=0.25):
    # Add a cool SUN as "moonlight", soft shadows, low energy
    bpy.ops.object.light_add(type='SUN', location=(0, 0, 10))
    moon = bpy.context.object
    moon.name = "MoonLight"
    # Cooler blue
    moon.data.color = (0.65, 0.75, 1.0)
    moon.data.energy = float(energy)
    if hasattr(moon.data, "angle"):
        moon.data.angle = math.radians(0.2)  # sharper moon shadows
    moon.data.use_shadow = True
    rx, ry, rz = direction_euler
    moon.rotation_euler = Euler((math.radians(rx), math.radians(ry), math.radians(rz)), 'XYZ')
    return moon

def apply_night_mode():
    # Remove sun(s)
    remove_all_sun_lights()
    # Night world
    setup_world_night(dark_strength=0.06)
    # Add moonlight
    add_moonlight(direction_euler=(35.0, 0.0, 120.0), energy=1.22)


# ========= Build the scene =========
ensure_scene_clean()
disable_world_emission_and_neutral_tone()
#setup_world_sky()

# setup_world_sky_nishita()


# Load binary scene (auto-detects gzip)
scene = load_scene_binary(SCENE_FILE)
base_dir = os.path.dirname(SCENE_FILE)

IS_NIGHT = bool(scene.get("is_night_mode", False)) or argv_has_flag("night")

objs = []
for item in scene["items"]:
    objs.append(build_mesh_item_bin(item, base_dir))

# Optional: first exported camera, if any
if scene["cameras"]:
    add_camera_from_bin(scene["cameras"][0])

# Optional: add exported lights
if scene["lights"]:
    add_lights_from_bin(scene["lights"])

sun_obj = ensure_physical_sun(scene.get("lights", []))
sun_dir = ( -sun_obj.matrix_world.to_quaternion() @ Vector((0,0,-1)) ).normalized()
# setup_world_sky_nishita(light_strength=0.25, camera_strength=1.0, sun_dir=sun_dir)
if IS_NIGHT:
    # Night: remove suns, set cool world, add moonlight
    apply_night_mode()
else:
    # Daylight path: HDRI if provided, else Nishita sky tied to sun
    if ENV_PATH:
        setup_world_env_hdri(
            ENV_PATH,
            light_strength=ENV_LIGHT_STRENGTH * 0.7,
            camera_strength=ENV_CAM_STRENGTH,
            rot_deg=ENV_ROT_DEG
        )
        if "ROT_DEG" in locals():
            sun_obj.rotation_euler.z = math.radians(ENV_ROT_DEG)
    else:
        setup_world_sky_nishita(light_strength=0.25, camera_strength=1.0, sun_dir=sun_dir)

if ENV_PATH and "ROT_DEG" in locals():
    sun_obj.rotation_euler.z = math.radians(ENV_ROT_DEG)


# after loading scene and before configure_render(...)
FIT_ASPECT = any(a.lower() in ("--fit-camera-aspect", "--fit-aspect", "--respect-camera-aspect")
                 for a in argv[2:])  # only after SCENE_FILE, OUTPUT_PATH

if scene["cameras"]:
    a = scene["cameras"][0].get("aspect", None)
    if a and RES_W and RES_H:
        # Case 1: both provided -> only change if explicitly asked
        if FIT_ASPECT:
            if RES_W / RES_H > a:
                RES_W = int(round(RES_H * a))
            else:
                RES_H = int(round(RES_W / a))
    elif a:
        # Case 2: one side missing/zero -> compute the other from aspect
        if RES_W and not RES_H:
            RES_H = int(round(RES_W / a))
        elif RES_H and not RES_W:
            RES_W = int(round(RES_H * a))


configure_render(OUTPUT_PATH,RES_W, RES_H)

# Render still
bpy.ops.render.render(write_still=True)

# Save .blend near the export (same behavior you used before)
blend_out = os.path.join(base_dir, "scene.blend")
bpy.ops.wm.save_as_mainfile(filepath=blend_out)
