"""Shared helpers for Phase 0 character kit R&D spikes (Blender 5.2.3 LTS)."""

from __future__ import annotations

import importlib
import math
from pathlib import Path
from typing import Iterable

import bpy
from mathutils import Vector

SPIKE_DIR = Path(__file__).resolve().parent
CHAR_KIT_DIR = SPIKE_DIR.parent
BASE_MESHES_DIR = CHAR_KIT_DIR / "base_meshes"
OUT_DIR = SPIKE_DIR / "out"

HERO_WORLD_HEIGHT_M = 1.65  # Exact unscaled Godot 4.7 world height for JobTower heroes.


def ensure_dirs() -> None:
    BASE_MESHES_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)


def import_mpfb():
    """Dynamically resolve MPFB2 extension module across Blender 5.2 repos."""
    for mod_name in ("bl_ext.user_default.mpfb", "bl_ext.blender_org.mpfb", "mpfb"):
        try:
            return importlib.import_module(mod_name)
        except ModuleNotFoundError:
            continue
    raise RuntimeError("MPFB2 extension is not installed or enabled in Blender.")


def reset_empty_scene(engine: str = "BLENDER_EEVEE") -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    scene.render.engine = engine
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.view_settings.view_transform = "AgX" if "AgX" in {
        i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items
    } else "Standard"
    scene.view_settings.exposure = 0.0
    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.08, 0.085, 0.10, 1.0)
        bg.inputs["Strength"].default_value = 0.55


def make_grey_resin_material(name: str = "StudioGreyResin") -> bpy.types.Material:
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.48, 0.49, 0.52, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.46
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.48
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_dark_resin_material(name: str = "StudioHairResin", color=(0.24, 0.25, 0.28, 1.0)) -> bpy.types.Material:
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = color
    bsdf.inputs["Roughness"].default_value = 0.42
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def setup_studio_raking_lights(center: Vector, radius: float) -> list[bpy.types.Object]:
    """3-point raking tabletop studio lights (warm key, cool rim, soft fill)."""
    created = []
    specs = [
        ("KeyLight", "AREA", (radius * 2.2, -radius * 2.4, radius * 2.1), (1.0, 0.96, 0.90), radius * radius * 95.0, radius * 1.1),
        ("FillLight", "AREA", (-radius * 2.4, -radius * 1.6, radius * 1.1), (0.78, 0.86, 1.0), radius * radius * 28.0, radius * 1.6),
        ("RimLight", "AREA", (0.2 * radius, radius * 2.5, radius * 1.9), (0.86, 0.92, 1.0), radius * radius * 75.0, radius * 0.9),
    ]
    for name, ltype, offset, color, energy, size in specs:
        ldata = bpy.data.lights.new(name=name, type=ltype)
        ldata.color = color
        ldata.energy = energy
        if ltype == "AREA":
            ldata.size = size
        lobj = bpy.data.objects.new(name=name, object_data=ldata)
        bpy.context.scene.collection.objects.link(lobj)
        lobj.location = center + Vector(offset)
        direction = center - lobj.location
        lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        created.append(lobj)
    return created


def aim_camera(
    cam: bpy.types.Object,
    target: Vector,
    distance: float,
    azimuth_deg: float,
    elevation_deg: float,
    lens_mm: float = 55.0,
) -> None:
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    # In Blender, character faces -Y by default.
    offset = Vector((
        math.sin(az) * math.cos(el),
        -math.cos(az) * math.cos(el),
        math.sin(el),
    )) * distance
    cam.location = target + offset
    cam.data.lens = lens_mm
    direction = target - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def world_aabb(objs: Iterable[bpy.types.Object]) -> tuple[Vector, Vector]:
    mins = Vector((1e9, 1e9, 1e9))
    maxs = Vector((-1e9, -1e9, -1e9))
    found = False
    deps = bpy.context.evaluated_depsgraph_get()
    for obj in objs:
        if obj.type != "MESH":
            continue
        ev = obj.evaluated_get(deps)
        mat = ev.matrix_world
        for corner in ev.bound_box:
            wc = mat @ Vector(corner)
            mins.x = min(mins.x, wc.x)
            mins.y = min(mins.y, wc.y)
            mins.z = min(mins.z, wc.z)
            maxs.x = max(maxs.x, wc.x)
            maxs.y = max(maxs.y, wc.y)
            maxs.z = max(maxs.z, wc.z)
            found = True
    if not found:
        return Vector((0, 0, 0)), Vector((0, 0, 1))
    return mins, maxs


def stitch_images_horizontal(image_paths: list[Path], out_path: Path) -> None:
    """Stitch equal-sized PNGs horizontally using Blender numpy (zero Pillow dep)."""
    import numpy as np

    loaded = []
    for p in image_paths:
        img = bpy.data.images.load(str(p), check_existing=False)
        w, h = img.size[0], img.size[1]
        arr = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(arr)
        loaded.append(arr.reshape((h, w, 4)))
        bpy.data.images.remove(img)
    strip = np.concatenate(loaded, axis=1)
    sh, sw, _ = strip.shape
    out_img = bpy.data.images.new("StripComposite", width=sw, height=sh, alpha=True)
    out_img.pixels.foreach_set(strip.ravel())
    out_img.filepath_raw = str(out_path)
    out_img.file_format = "PNG"
    out_img.save()
    bpy.data.images.remove(out_img)


def get_vgroup_centroid(obj: bpy.types.Object, vgroup_name: str) -> Vector | None:
    vg = obj.vertex_groups.get(vgroup_name)
    if vg is None:
        return None
    idx = vg.index
    acc = Vector((0.0, 0.0, 0.0))
    total_w = 0.0
    mw = obj.matrix_world
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group == idx and g.weight > 0.01:
                acc += (mw @ v.co) * g.weight
                total_w += g.weight
                break
    if total_w <= 1e-6:
        return None
    return acc / total_w
