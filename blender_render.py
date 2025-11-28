import bpy
import sys
import json
import os
from mathutils import Vector, Euler
import math

argv = sys.argv
argv = argv[argv.index("--") + 1:] if "--" in argv else []

SCENE_JSON = os.path.abspath(argv[0])
OUTPUT_PATH = os.path.abspath(argv[1]) if len(argv) > 1 else os.path.join(os.path.dirname(SCENE_JSON), "render.png")

# ========= Settings you can tweak =========
USE_CYCLES = True
DEVICE = "CPU"  # "CPU" or "GPU" (must be configured in Blender preferences for GPU)
UNITY_TO_BLENDER_AXES = True  # convert (x,y,z)_Unity -> (x,z,-y)_Blender
FLIP_V = True  # Unity textures often need V flip: v = 1 - v
SMOOTH_SHADING = True

# ========= Helpers =========
def unity_to_blender(v):
    # Unity (x, y, z) -> Blender (x, z, -y)
    if not UNITY_TO_BLENDER_AXES:
        return (v["x"], v["y"], v["z"])
    return (v["x"], v["z"], v["y"])


# def unity_to_blender_pos(v):
#     return (v["x"], v["z"], -v["y"]) if UNITY_TO_BLENDER_AXES else (v["x"], v["y"], v["z"])
def unity_to_blender_pos(v):
    # Unity (x,y,z) to Blender (x,z,-y), but flip Z forward so Y axis is correct
    return (v["x"], v["z"], v["y"])

def unity_to_blender_rot(rot):
    # Unity rotations are in degrees; Blender expects radians
    # Unity is left-handed Y-up; Blender is right-handed Z-up
    # Swizzle and invert as needed
    # rx = math.radians(rot["x"])
    # ry = math.radians(rot["y"])
    # rz = math.radians(rot["z"])
    # return Euler((rx, rz, -ry), 'XYZ')

    rx = 90 - rot["x"]
    ry = -rot["z"]
    rz = -rot["y"]

    print(rx, ry, rz)
    # return Euler((rx, ry, rz), 'XYZ')
    return Euler((math.radians(rx), math.radians(ry), math.radians(rz)), 'XYZ')

def ensure_scene_clean():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # for b in bpy.data.batch_remove(bpy.data.objects):  # safety on older versions
    #     pass

def build_mesh_item(item, base_dir):
    name = item.get("name", "ImportedMesh")
    verts_json = item["vertices"]  # list of dicts {x,y,z}
    uvs_json   = item.get("uvs", [])  # list of dicts {u,v}
    faces_json = item["faces"]  # list of dicts {a,b,c}
    tex_rel    = item.get("texture")

    # Create mesh + object
    mesh = bpy.data.meshes.new(name + "_Mesh")
    obj  = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)

    # ---- geometry ----
    verts = [unity_to_blender(v) for v in verts_json]
    faces = [(f["a"], f["b"], f["c"]) for f in faces_json]
    mesh.from_pydata(verts, [], faces)
    mesh.update(calc_edges=True, calc_edges_loose=True)

    # ---- UVs ----
    # If UVs are per-vertex, set each loop's uv from its vertex index
    if uvs_json:
        if not mesh.uv_layers:
            mesh.uv_layers.new(name="UVMap")
        uv_layer = mesh.uv_layers.active.data
        for li, loop in enumerate(mesh.loops):
            uv = uvs_json[loop.vertex_index]
            u = uv["u"]
            v = 1.0 - uv["v"] if FLIP_V else uv["v"]
            uv_layer[li].uv = (u, v)

    # ---- material & texture ----
    if tex_rel:
        tex_path = tex_rel
        if not os.path.isabs(tex_path):
            tex_path = os.path.join(base_dir, tex_rel)
        if os.path.exists(tex_path):
            mat = bpy.data.materials.new(name + "_Mat")
            mat.use_nodes = True
            nt = mat.node_tree
            bsdf = nt.nodes.get("Principled BSDF")
            tex_node = nt.nodes.new("ShaderNodeTexImage")
            tex_node.image = bpy.data.images.load(tex_path)
            nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])

            # Slightly reduce roughness to get more “photoreal” specular
            bsdf.inputs["Roughness"].default_value = 0.45

            spec = bsdf.inputs.get("Specular") or bsdf.inputs.get("Specular IOR Level")
            if spec:
              spec.default_value = 0.5

            if len(obj.data.materials) == 0:
                obj.data.materials.append(mat)
            else:
                obj.data.materials[0] = mat

    # ---- shading ----
    if SMOOTH_SHADING:
        # mark all faces smooth (works in 3.x and 4.x)
        if len(mesh.polygons):
            for p in mesh.polygons:
                p.use_smooth = True

    if hasattr(mesh, "use_auto_smooth"):
        mesh.use_auto_smooth = True
        mesh.auto_smooth_angle = 1.0472  # ~60°

    return obj

def add_lighting_and_camera(objs):
    # World light
    world = bpy.context.scene.world
    if world is None:
        world = bpy.data.worlds.new("World")
        bpy.context.scene.world = world
    world.use_nodes = True
    wnt = world.node_tree
    bg = wnt.nodes.get("Background")
    if bg:
        bg.inputs["Strength"].default_value = 0.9

    # Key light
    bpy.ops.object.light_add(type='AREA', location=(2.5, -2.5, 2.5))
    key = bpy.context.object
    key.data.energy = 1200
    key.data.size = 1.5

    # # Fill light
    bpy.ops.object.light_add(type='AREA', location=(-2.8, 2.0, 1.5))
    fill = bpy.context.object
    fill.data.energy = 600
    fill.data.size = 2.0

    # Rim light
    bpy.ops.object.light_add(type='AREA', location=(-2.0, -2.0, 3.0))
    rim = bpy.context.object
    rim.data.energy = 400
    rim.data.size = 1.8

    # Camera framing
    # Compute bounding box of all objects
    min_v = Vector((1e9, 1e9, 1e9))
    max_v = Vector((-1e9, -1e9, -1e9))
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for o in objs:
        me = o.evaluated_get(depsgraph).to_mesh()
        for v in me.vertices:
            co = o.matrix_world @ v.co
            min_v.x, min_v.y, min_v.z = min(min_v.x, co.x), min(min_v.y, co.y), min(min_v.z, co.z)
            max_v.x, max_v.y, max_v.z = max(max_v.x, co.x), max(max_v.y, co.y), max(max_v.z, co.z)
        o.evaluated_get(depsgraph).to_mesh_clear()

    center = (min_v + max_v) * 0.5
    size = (max_v - min_v).length
    dist = max(2.5, size * 1.2)

    # Add camera
    bpy.ops.object.camera_add(location=(center.x + dist, center.y - dist, center.z + dist*0.6))
    cam = bpy.context.object
    cam.data.lens = 50
    cam.data.clip_start = 0.01
    cam.data.clip_end = 1000
    bpy.context.scene.camera = cam

    # Aim camera at center
    direction = center - cam.location
    cam.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()

def add_lights_from_json(lights):
    for l in lights:
        loc = unity_to_blender_pos(l["position"])
        rot = unity_to_blender_rot(l["rotation"])
        light_type = l.get("type", "POINT").upper()
        bpy.ops.object.light_add(type=light_type, location=loc)
        light_obj = bpy.context.object
        light_obj.rotation_euler = rot
        light_data = light_obj.data
        light_data.energy = l.get("intensity", 1000)
        if light_type == "AREA":
            light_data.size = l.get("size", 1.0)

def add_camera_from_json(cam_data):
    loc = unity_to_blender_pos(cam_data["position"])
    rot = unity_to_blender_rot(cam_data["rotation"])
    bpy.ops.object.camera_add(location=loc)
    cam = bpy.context.object
    cam.rotation_euler = rot
    # cam.data.lens = cam_data.get("focalLength", 50)

    fov = cam_data["fov"]

    cam.data.display_size = fov

    sensor_width = 36
    focal_length = (sensor_width / 2) / math.tan(math.radians(fov) / 2)
    cam.data.lens = focal_length

    bpy.context.scene.camera = cam

def configure_render(output_path):
    sce = bpy.context.scene
    if USE_CYCLES:
        sce.render.engine = 'CYCLES'
        sce.cycles.device = DEVICE
        sce.cycles.samples = 64
        sce.cycles.max_bounces = 8
        sce.cycles.use_denoising = True
    else:
        sce.render.engine = 'BLENDER_EEVEE'

    sce.render.image_settings.file_format = 'PNG'
    sce.render.resolution_x = 1280
    sce.render.resolution_y = 720
    sce.render.resolution_percentage = 100
    sce.render.filepath = output_path

# ========= Build =========
ensure_scene_clean()

with open(SCENE_JSON, "r") as f:
    scene_data = json.load(f)

base_dir = os.path.dirname(SCENE_JSON)

items = []
if "items" in scene_data:
    items = scene_data["items"]
else:
    # adapt single-mesh to items
    items = [scene_data]

objs = []
for item in items:
    objs.append(build_mesh_item(item, base_dir))

# add_lighting_and_camera(objs)
if "lights" in scene_data:
    add_lights_from_json(scene_data["lights"])

if "cameras" in scene_data:
    add_camera_from_json(scene_data["cameras"][0])

configure_render(OUTPUT_PATH)


# # # Render
bpy.ops.render.render(write_still=True)

bpy.ops.wm.save_as_mainfile(filepath="/Users/ajmaljamal/Desktop/blender_render/scene.blend")