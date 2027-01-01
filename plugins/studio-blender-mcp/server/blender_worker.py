"""Persistent Blender 5.2 LTS worker implementing visual-critique & geometric QA tools.

Can run in two modes:
  1. Headless CLI daemon:
       blender.exe --background --python-exit-code 1 --python blender_worker.py -- --host 127.0.0.1 --port 0 --mode headless
  2. Live GUI bridge (imported by studio_blender_bridge addon):
       Requests arrive on a background TCP thread, execute safely on Blender's main thread via bpy.app.timers.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import os
import queue
import socket
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

_CHECKPOINTS: dict[str, str] = {}
_TEMP_DIR = Path(tempfile.mkdtemp(prefix="studio_blender_mcp_"))


def _safe_float(v: float) -> float:
    if not math.isfinite(v):
        return 0.0
    return round(float(v), 5)


def _world_aabb(objs: list[bpy.types.Object]) -> tuple[Vector, Vector, bool]:
    mins = Vector((1e9, 1e9, 1e9))
    maxs = Vector((-1e9, -1e9, -1e9))
    found = False
    deps = bpy.context.evaluated_depsgraph_get()
    for obj in objs:
        if obj.type not in ("MESH", "CURVE"):
            continue
        ev = obj.evaluated_get(deps)
        if obj.type == "CURVE":
            try:
                mesh = ev.to_mesh()
                mw = ev.matrix_world
                for v in mesh.vertices:
                    wc = mw @ v.co
                    mins.x = min(mins.x, wc.x)
                    mins.y = min(mins.y, wc.y)
                    mins.z = min(mins.z, wc.z)
                    maxs.x = max(maxs.x, wc.x)
                    maxs.y = max(maxs.y, wc.y)
                    maxs.z = max(maxs.z, wc.z)
                    found = True
                ev.to_mesh_clear()
                continue
            except Exception:
                pass
        mw = ev.matrix_world
        for corner in ev.bound_box:
            wc = mw @ Vector(corner)
            mins.x = min(mins.x, wc.x)
            mins.y = min(mins.y, wc.y)
            mins.z = min(mins.z, wc.z)
            maxs.x = max(maxs.x, wc.x)
            maxs.y = max(maxs.y, wc.y)
            maxs.z = max(maxs.z, wc.z)
            found = True
    if not found:
        return Vector((0, 0, 0)), Vector((0, 0, 1)), False
    return mins, maxs, True


def _visible_renderable_objs() -> list[bpy.types.Object]:
    return [
        o for o in bpy.data.objects
        if o.type in ("MESH", "CURVE") and not o.hide_render and not o.hide_viewport
    ]


def _get_primary_armature() -> bpy.types.Object | None:
    for o in bpy.data.objects:
        if o.type == "ARMATURE":
            return o
    return None


def _get_bone_world_pos(arm_obj: bpy.types.Object, bone_name: str, use_tail: bool = False) -> Vector | None:
    pb = arm_obj.pose.bones.get(bone_name)
    if pb is None:
        return None
    local = pb.tail if use_tail else pb.head
    return arm_obj.matrix_world @ local


def _ensure_eevee(scene: bpy.types.Scene) -> None:
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    try:
        items = {i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items}
        scene.view_settings.view_transform = "AgX" if "AgX" in items else "Standard"
    except Exception:
        pass


def _make_clay_material() -> bpy.types.Material:
    mat = bpy.data.materials.get("_StudioMcpClay") or bpy.data.materials.new("_StudioMcpClay")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        mat.node_tree.nodes.clear()
        out = mat.node_tree.nodes.new("ShaderNodeOutputMaterial")
        bsdf = mat.node_tree.nodes.new("ShaderNodeBsdfPrincipled")
        mat.node_tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    bsdf.inputs["Base Color"].default_value = (0.50, 0.51, 0.54, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.45
    return mat


def _zone_id_color(obj_name: str) -> tuple[float, float, float, float]:
    """Return a high-contrast semantic matte color for clipping/boundary inspection."""
    n = obj_name.lower()
    if any(k in n for k in ("skin", "body")):
        return (0.98, 0.72, 0.58, 1.0)  # warm peach
    if "hood" in n:
        return (0.05, 0.85, 0.25, 1.0)  # bright emerald
    if any(k in n for k in ("cape", "cloak")):
        return (0.05, 0.78, 0.75, 1.0)  # teal
    if any(k in n for k in ("tunic", "jerkin", "shirt", "robe", "armor")):
        return (0.90, 0.12, 0.15, 1.0)  # crimson
    if any(k in n for k in ("trouser", "pant", "leg")):
        return (0.12, 0.35, 0.96, 1.0)  # cobalt
    if any(k in n for k in ("spaulder", "pauldron", "shoulder")):
        return (0.12, 0.92, 0.98, 1.0)  # bright cyan
    if any(k in n for k in ("bracer", "glove", "hand")):
        return (0.98, 0.90, 0.08, 1.0)  # vivid yellow
    if "lace" in n:
        return (0.98, 0.12, 0.82, 1.0)  # magenta
    if any(k in n for k in ("boot", "shoe")):
        return (0.98, 0.45, 0.05, 1.0)  # orange
    if "mask" in n:
        return (0.62, 0.18, 0.96, 1.0)  # purple
    if "hair" in n:
        return (0.64, 0.34, 0.12, 1.0)  # amber-brown
    if any(k in n for k in ("belt", "pouch", "buckle")):
        return (0.55, 0.95, 0.12, 1.0)  # lime
    if any(k in n for k in ("weapon", "dagger", "sword", "sheath", "prop", "whetstone")):
        return (0.95, 0.95, 0.98, 1.0)  # white-silver
    # Fallback distinct hashed hue
    import colorsys
    h = (sum(ord(c) * (i + 7) for i, c in enumerate(n)) % 360) / 360.0
    r, g, b = colorsys.hsv_to_rgb(h, 0.82, 0.92)
    return (r, g, b, 1.0)


def _make_zone_id_material(obj_name: str) -> bpy.types.Material:
    safe = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in obj_name)
    mat = bpy.data.materials.new(f"_StudioMcpZone_{safe}")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = _zone_id_color(obj_name)
    bsdf.inputs["Roughness"].default_value = 0.88
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.08
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


@contextlib.contextmanager
def _temp_studio_rig(center: Vector, radius: float, clay: bool, zone_id: bool = False, include_hidden_meshes: bool = False):
    """Temporarily install raking 3-point lights, camera, and optional clay/zone-id materials; restore cleanly."""
    scene = bpy.context.scene
    prev_cam = scene.camera
    prev_engine = scene.render.engine
    prev_res = (scene.render.resolution_x, scene.render.resolution_y)
    prev_samples = getattr(scene.eevee, "taa_render_samples", 16)
    prev_world = scene.world
    prev_hide_lights: list[tuple[bpy.types.Object, bool]] = []
    temp_objs: list[bpy.types.Object] = []
    temp_mats: list[bpy.types.Material] = []
    saved_mats: list[tuple[bpy.types.Object, list[bpy.types.Material | None]]] = []

    _ensure_eevee(scene)
    for o in bpy.data.objects:
        if o.type == "LIGHT":
            prev_hide_lights.append((o, o.hide_render))
            o.hide_render = True

    world = bpy.data.worlds.new("_StudioMcpWorld")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.085, 0.09, 0.105, 1.0)
        bg.inputs["Strength"].default_value = 0.60
    scene.world = world

    specs = [
        ("_McpKey", (radius * 2.2, -radius * 2.4, radius * 2.1), (1.0, 0.96, 0.90), max(8.0, radius * radius * 95.0), max(0.3, radius * 1.1)),
        ("_McpFill", (-radius * 2.4, -radius * 1.6, radius * 1.1), (0.78, 0.86, 1.0), max(4.0, radius * radius * 30.0), max(0.4, radius * 1.6)),
        ("_McpRim", (0.2 * radius, radius * 2.5, radius * 1.9), (0.86, 0.92, 1.0), max(6.0, radius * radius * 75.0), max(0.3, radius * 0.9)),
    ]
    for name, offset, color, energy, size in specs:
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.color = color
        ld.energy = energy
        ld.size = size
        lo = bpy.data.objects.new(name=name, object_data=ld)
        scene.collection.objects.link(lo)
        lo.location = center + Vector(offset)
        lo.rotation_euler = (center - lo.location).to_track_quat("-Z", "Y").to_euler()
        temp_objs.append(lo)

    cd = bpy.data.cameras.new("_McpCam")
    cam = bpy.data.objects.new("_McpCam", cd)
    scene.collection.objects.link(cam)
    scene.camera = cam
    temp_objs.append(cam)

    target_meshes = (
        [o for o in bpy.data.objects if o.type == "MESH" and o.data is not None]
        if include_hidden_meshes
        else _visible_renderable_objs()
    )
    if zone_id:
        for o in target_meshes:
            if o.type == "MESH" and o.data is not None:
                saved_mats.append((o, list(o.data.materials)))
                zmat = _make_zone_id_material(o.name)
                temp_mats.append(zmat)
                o.data.materials.clear()
                o.data.materials.append(zmat)
    elif clay:
        clay_mat = _make_clay_material()
        temp_mats.append(clay_mat)
        for o in target_meshes:
            if o.type == "MESH" and o.data is not None:
                saved_mats.append((o, list(o.data.materials)))
                o.data.materials.clear()
                o.data.materials.append(clay_mat)

    try:
        yield cam
    finally:
        for o, orig in saved_mats:
            try:
                o.data.materials.clear()
                for m in orig:
                    o.data.materials.append(m)
            except Exception:
                pass
        for o, was_hidden in prev_hide_lights:
            try:
                o.hide_render = was_hidden
            except Exception:
                pass
        for o in temp_objs:
            data = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            if isinstance(data, bpy.types.Camera):
                bpy.data.cameras.remove(data, do_unlink=True)
            elif isinstance(data, bpy.types.Light):
                bpy.data.lights.remove(data, do_unlink=True)
        for m in temp_mats:
            bpy.data.materials.remove(m, do_unlink=True)
        scene.world = prev_world
        bpy.data.worlds.remove(world, do_unlink=True)
        scene.camera = prev_cam
        scene.render.engine = prev_engine
        scene.render.resolution_x, scene.render.resolution_y = prev_res
        if hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = prev_samples


def _aim_cam(cam: bpy.types.Object, target: Vector, distance: float, azimuth_deg: float, elevation_deg: float, lens_mm: float = 55.0) -> None:
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    offset = Vector((
        math.sin(az) * math.cos(el),
        -math.cos(az) * math.cos(el),
        math.sin(el),
    )) * distance
    cam.location = target + offset
    cam.data.lens = lens_mm
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()


def _stitch_grid(rows: list[list[Path]], out_path: Path) -> None:
    """Stitch a 2D list of equal-sized PNGs into one composite PNG using Blender numpy."""
    row_arrays = []
    for row in rows:
        tiles = []
        for p in row:
            img = bpy.data.images.load(str(p), check_existing=False)
            w, h = img.size[0], img.size[1]
            arr = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(arr)
            tiles.append(arr.reshape((h, w, 4)))
            bpy.data.images.remove(img)
        row_arrays.append(np.concatenate(tiles, axis=1))
    # Blender image pixel buffer origin is bottom-left, so flip row order visually top-to-bottom.
    canvas = np.concatenate(list(reversed(row_arrays)), axis=0)
    ch, cw, _ = canvas.shape
    out_img = bpy.data.images.new("_McpComposite", width=cw, height=ch, alpha=True)
    out_img.pixels.foreach_set(canvas.ravel())
    out_img.filepath_raw = str(out_path)
    out_img.file_format = "PNG"
    out_img.save()
    bpy.data.images.remove(out_img)


def _resolve_region_focus(region: str, target: str) -> tuple[Vector, float, float]:
    """Return (focus_center, distance, lens_mm) for semantic regions or object/bone names."""
    objs = _visible_renderable_objs()
    mins, maxs, _ = _world_aabb(objs)
    full_center = (mins + maxs) * 0.5
    height = max(0.25, maxs.z - mins.z)
    arm = _get_primary_armature()

    if target:
        obj = bpy.data.objects.get(target)
        if obj is not None:
            omin, omax, ok = _world_aabb([obj])
            if ok:
                oc = (omin + omax) * 0.5
                rad = max(0.12, (omax - omin).length * 0.5)
                return oc, rad * 2.4, 60.0
        if arm is not None:
            bp = _get_bone_world_pos(arm, target)
            if bp is not None:
                return bp, max(0.35, height * 0.32), 70.0

    r = region.lower().strip()
    if r in ("face", "head"):
        bp = _get_bone_world_pos(arm, "Head") if arm else None
        fc = bp if bp is not None else Vector((full_center.x, full_center.y - 0.02, maxs.z - height * 0.095))
        return fc, max(0.45, height * 0.34), 85.0
    if r == "hair":
        bp = _get_bone_world_pos(arm, "Head") if arm else None
        fc = (bp + Vector((0, 0, height * 0.03))) if bp is not None else Vector((full_center.x, full_center.y, maxs.z - height * 0.07))
        return fc, max(0.50, height * 0.38), 78.0
    if r == "hands":
        bp = _get_bone_world_pos(arm, "Hand.L") if arm else None
        fc = bp if bp is not None else Vector((full_center.x + height * 0.25, full_center.y, full_center.z + height * 0.08))
        return fc, max(0.42, height * 0.32), 70.0
    if r == "boots":
        return Vector((full_center.x, full_center.y, mins.z + height * 0.10)), max(0.65, height * 0.55), 65.0
    if r == "neck":
        bp = _find_bone_world_pos(arm, ("Neck", "neck_01", "neck")) if arm else None
        fc = bp if bp is not None else Vector((full_center.x, full_center.y, maxs.z - height * 0.16))
        return fc, max(0.42, height * 0.34), 80.0
    if r == "elbow":
        bp = _find_bone_world_pos(arm, ("LowerArm.L", "lowerarm_l", "LowerArm.R", "lowerarm_r")) if arm else None
        fc = bp if bp is not None else Vector((full_center.x + height * 0.18, full_center.y, mins.z + height * 0.68))
        return fc, max(0.44, height * 0.34), 75.0
    if r == "hips":
        bp = _find_bone_world_pos(arm, ("Hips", "pelvis", "hips")) if arm else None
        fc = bp if bp is not None else Vector((full_center.x, full_center.y, mins.z + height * 0.52))
        return fc, max(0.62, height * 0.50), 62.0
    if r in ("cloak", "cape"):
        return Vector((full_center.x, full_center.y + height * 0.06, mins.z + height * 0.52)), max(1.3, height * 1.15), 55.0
    return full_center, height * 1.95, 58.0


def _find_bone_name(arm_obj: bpy.types.Object | None, candidates: tuple[str, ...]) -> str | None:
    if arm_obj is None or arm_obj.data is None:
        return None
    for name in candidates:
        if name in arm_obj.data.bones:
            return name
    return None


def _find_bone_world_pos(arm_obj: bpy.types.Object | None, candidates: tuple[str, ...], use_tail: bool = False) -> Vector | None:
    bn = _find_bone_name(arm_obj, candidates)
    if bn is None or arm_obj is None:
        return None
    return _get_bone_world_pos(arm_obj, bn, use_tail=use_tail)


# ---------------------------------------------------------------------------
# Tool Handlers
# ---------------------------------------------------------------------------

def handle_scene_open(args: dict[str, Any]) -> dict[str, Any]:
    path = args.get("path", "")
    reset_empty = bool(args.get("reset_empty", False))
    engine = args.get("render_engine", "BLENDER_EEVEE")
    if reset_empty or not path:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.unit_settings.system = "METRIC"
        scene.unit_settings.scale_length = 1.0
        _ensure_eevee(scene)
        scene.render.engine = engine
        return {"status": "ok", "mode": "empty", "filepath": ""}
    p = Path(path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"Blend file not found: {p}")
    bpy.ops.wm.open_mainfile(filepath=str(p))
    bpy.context.scene.render.engine = engine
    return {"status": "ok", "filepath": str(p), "object_count": len(bpy.data.objects)}


def handle_scene_save(args: dict[str, Any]) -> dict[str, Any]:
    path = args.get("path", "")
    checkpoint = args.get("checkpoint_name", "")
    saved_path = ""
    if path:
        p = Path(path).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(p))
        saved_path = str(p)
    cp_path = ""
    if checkpoint:
        safe = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in checkpoint)
        cp = _TEMP_DIR / f"cp_{safe}.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(cp), copy=True)
        _CHECKPOINTS[checkpoint] = str(cp)
        cp_path = str(cp)
    elif not path:
        if bpy.data.filepath:
            bpy.ops.wm.save_mainfile()
            saved_path = bpy.data.filepath
    return {"status": "ok", "saved_path": saved_path, "checkpoint": checkpoint, "checkpoint_path": cp_path, "checkpoints": list(_CHECKPOINTS.keys())}


def handle_undo_checkpoint(args: dict[str, Any]) -> dict[str, Any]:
    name = args.get("checkpoint_name", "")
    if not _CHECKPOINTS:
        raise RuntimeError("No checkpoints saved in this session.")
    if not name:
        name = list(_CHECKPOINTS.keys())[-1]
    if name not in _CHECKPOINTS:
        raise KeyError(f"Unknown checkpoint '{name}'. Available: {list(_CHECKPOINTS.keys())}")
    bpy.ops.wm.open_mainfile(filepath=_CHECKPOINTS[name])
    return {"status": "ok", "restored_checkpoint": name, "object_count": len(bpy.data.objects)}


def handle_scene_inspect(args: dict[str, Any]) -> dict[str, Any]:
    inc_bones = bool(args.get("include_bones", True))
    inc_actions = bool(args.get("include_actions", True))
    inc_mats = bool(args.get("include_materials", True))
    objs_out = []
    for o in bpy.data.objects:
        entry: dict[str, Any] = {
            "name": o.name,
            "type": o.type,
            "parent": o.parent.name if o.parent else None,
            "scale": [_safe_float(x) for x in o.scale],
            "extras": {k: o[k] for k in o.keys() if not k.startswith("_") and isinstance(o[k], (int, float, str, bool))},
        }
        if o.type == "MESH" and o.data is not None:
            mins, maxs, ok = _world_aabb([o])
            tris = sum(max(1, len(p.vertices) - 2) for p in o.data.polygons)
            entry.update({
                "verts": len(o.data.vertices),
                "faces": len(o.data.polygons),
                "tris": tris,
                "uv_layers": [u.name for u in o.data.uv_layers],
                "vertex_groups": len(o.vertex_groups),
                "modifiers": [m.type for m in o.modifiers],
            })
            if ok:
                entry["aabb_min"] = [_safe_float(x) for x in mins]
                entry["aabb_max"] = [_safe_float(x) for x in maxs]
                entry["size"] = [_safe_float(maxs[i] - mins[i]) for i in range(3)]
        elif o.type == "ARMATURE" and o.data is not None:
            entry["bone_count"] = len(o.data.bones)
            if inc_bones:
                entry["bones"] = [b.name for b in o.data.bones]
        objs_out.append(entry)

    out: dict[str, Any] = {
        "blender_version": bpy.app.version_string,
        "filepath": bpy.data.filepath,
        "render_engine": bpy.context.scene.render.engine,
        "fps": bpy.context.scene.render.fps,
        "frame_range": [bpy.context.scene.frame_start, bpy.context.scene.frame_end],
        "objects": objs_out,
        "checkpoints": list(_CHECKPOINTS.keys()),
    }
    if inc_actions:
        out["actions"] = [
            {"name": a.name, "frame_range": [_safe_float(a.frame_range[0]), _safe_float(a.frame_range[1])]}
            for a in bpy.data.actions
        ]
    if inc_mats:
        out["materials"] = [m.name for m in bpy.data.materials]
    return out


def handle_run_blender_python(args: dict[str, Any]) -> dict[str, Any]:
    code = args.get("code", "")
    script_path = args.get("script_path", "")
    extra_args = args.get("args", {})
    if script_path:
        code = Path(script_path).read_text(encoding="utf-8")
    if not code:
        raise ValueError("Provide 'code' or 'script_path'.")
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    ns: dict[str, Any] = {"bpy": bpy, "args": extra_args, "result": {}}
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        exec(compile(code, script_path or "<mcp_exec>", "exec"), ns, ns)
    bpy.context.view_layer.update()
    res = ns.get("result", {})
    try:
        json.dumps(res)
    except TypeError:
        res = repr(res)
    return {
        "status": "ok",
        "result": res,
        "stdout": buf_out.getvalue()[-4000:],
        "stderr": buf_err.getvalue()[-2000:],
    }


def handle_render_closeup(args: dict[str, Any]) -> dict[str, Any]:
    region = args.get("region", "full")
    target = args.get("target", "")
    out_path = Path(args.get("output_path") or (_TEMP_DIR / f"closeup_{region}.png")).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    clay = bool(args.get("clay", True))
    zone_id = bool(args.get("zone_id", False))
    az = float(args.get("azimuth_deg", 24.0))
    el = float(args.get("elevation_deg", 8.0))
    res = int(args.get("resolution", 640))
    zoom_pad = float(args.get("zoom_pad", 1.0))

    focus, dist, lens = _resolve_region_focus(region, target)
    scene = bpy.context.scene
    with _temp_studio_rig(focus, radius=max(0.4, dist * 0.55), clay=clay, zone_id=zone_id) as cam:
        scene.render.resolution_x = res
        scene.render.resolution_y = res
        if hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = 20
        _aim_cam(cam, focus, dist * zoom_pad, az, el, lens)
        scene.render.filepath = str(out_path)
        bpy.ops.render.render(write_still=True)
    return {"status": "ok", "output_path": str(out_path), "region": region, "resolution": res}


def handle_render_turntable(args: dict[str, Any]) -> dict[str, Any]:
    angles_n = max(1, min(8, int(args.get("angles", 4))))
    out_path = Path(args.get("output_path") or (_TEMP_DIR / "turntable.png")).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    clay = bool(args.get("clay", True))
    zone_id = bool(args.get("zone_id", False))
    el = float(args.get("elevation_deg", 8.0))
    tile = max(256, min(1024, int(args.get("tile_size", 420))))
    inc_face = bool(args.get("include_face_closeup", True))

    focus, dist, lens = _resolve_region_focus("full", "")
    scene = bpy.context.scene
    tiles: list[Path] = []
    with _temp_studio_rig(focus, radius=max(0.6, dist * 0.45), clay=clay, zone_id=zone_id) as cam:
        scene.render.resolution_x = tile
        scene.render.resolution_y = tile
        if hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = 16
        for i in range(angles_n):
            az = (i / angles_n) * 360.0
            _aim_cam(cam, focus, dist, az, el, lens)
            tp = _TEMP_DIR / f"_tt_{i}.png"
            scene.render.filepath = str(tp)
            bpy.ops.render.render(write_still=True)
            tiles.append(tp)
        if inc_face:
            f_focus, f_dist, f_lens = _resolve_region_focus("face", "")
            _aim_cam(cam, f_focus, f_dist, 22.0, 4.0, f_lens)
            tp = _TEMP_DIR / "_tt_face.png"
            scene.render.filepath = str(tp)
            bpy.ops.render.render(write_still=True)
            tiles.append(tp)
    _stitch_grid([tiles], out_path)
    for tp in tiles:
        tp.unlink(missing_ok=True)
    return {"status": "ok", "output_path": str(out_path), "tiles": len(tiles), "tile_size": tile}


def handle_render_anim_contact_sheet(args: dict[str, Any]) -> dict[str, Any]:
    action_name = args.get("action_name", "")
    frames_n = max(2, min(12, int(args.get("frames", 8))))
    out_path = Path(args.get("output_path") or (_TEMP_DIR / f"contact_{action_name or 'anim'}.png")).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    clay = bool(args.get("clay", True))
    zone_id = bool(args.get("zone_id", False))
    cam_angles = args.get("camera_angles") or ["side", "front_34"]
    tile = max(200, min(640, int(args.get("tile_size", 320))))

    scene = bpy.context.scene
    arm = _get_primary_armature()
    prev_frame = scene.frame_current
    prev_action = arm.animation_data.action if (arm and arm.animation_data) else None
    act = bpy.data.actions.get(action_name) if action_name else prev_action
    if arm is not None and act is not None:
        arm.animation_data_create()
        arm.animation_data.action = act
        f0, f1 = int(act.frame_range[0]), int(act.frame_range[1])
    else:
        f0, f1 = scene.frame_start, scene.frame_end
    if f1 <= f0:
        f1 = f0 + 1
    sampled = [int(round(f0 + (f1 - f0) * (i / max(1, frames_n - 1)))) for i in range(frames_n)]

    focus, dist, lens = _resolve_region_focus("full", "")
    angle_map = {"front": (0.0, 6.0), "front_34": (38.0, 8.0), "side": (82.0, 6.0), "back_34": (142.0, 10.0), "back": (180.0, 8.0)}

    rows: list[list[Path]] = []
    temp_files: list[Path] = []
    try:
        with _temp_studio_rig(focus, radius=max(0.6, dist * 0.45), clay=clay, zone_id=zone_id) as cam:
            scene.render.resolution_x = tile
            scene.render.resolution_y = tile
            if hasattr(scene.eevee, "taa_render_samples"):
                scene.eevee.taa_render_samples = 12
            for r_idx, ang_name in enumerate(cam_angles):
                az, el = angle_map.get(ang_name, (45.0, 8.0))
                _aim_cam(cam, focus, dist, az, el, lens)
                row_paths: list[Path] = []
                for c_idx, f in enumerate(sampled):
                    scene.frame_set(f)
                    tp = _TEMP_DIR / f"_cs_{r_idx}_{c_idx}.png"
                    scene.render.filepath = str(tp)
                    bpy.ops.render.render(write_still=True)
                    row_paths.append(tp)
                    temp_files.append(tp)
                rows.append(row_paths)
        _stitch_grid(rows, out_path)
    finally:
        for tp in temp_files:
            tp.unlink(missing_ok=True)
        if arm is not None and arm.animation_data is not None:
            arm.animation_data.action = prev_action
        scene.frame_set(prev_frame)
    return {"status": "ok", "output_path": str(out_path), "sampled_frames": sampled, "camera_angles": cam_angles}


def handle_check_clipping(args: dict[str, Any]) -> dict[str, Any]:
    action_name = args.get("action_name", "")
    pairs = list(args.get("pairs") or [])
    auto_pairs = bool(args.get("auto_pairs", False))
    ignore_raw = args.get("ignore_pairs") or []
    ignore_set = {frozenset((str(p[0]).lower(), str(p[1]).lower())) for p in ignore_raw if len(p) >= 2}
    frame_step = max(1, int(args.get("frame_step", 1)))
    min_overlap = int(args.get("min_overlap_faces", 2))

    scene = bpy.context.scene
    arm = _get_primary_armature()
    prev_frame = scene.frame_current
    prev_action = arm.animation_data.action if (arm and arm.animation_data) else None
    act = bpy.data.actions.get(action_name) if action_name else prev_action

    if arm is not None and act is not None:
        arm.animation_data_create()
        arm.animation_data.action = act
        f0, f1 = int(act.frame_range[0]), int(act.frame_range[1])
    else:
        f0, f1 = scene.frame_current, scene.frame_current

    # Automatic all-pairs matrix (excludes eyes and ignore_pairs) or legacy smart pairing
    if not pairs:
        meshes = [o for o in bpy.data.objects if o.type == "MESH" and not o.hide_render]
        if auto_pairs:
            cand = [o.name for o in meshes if "eye" not in o.name.lower()]
            for i in range(len(cand)):
                for j in range(i + 1, len(cand)):
                    if frozenset((cand[i].lower(), cand[j].lower())) not in ignore_set:
                        pairs.append([cand[i], cand[j]])
        else:
            cloth = [o.name for o in meshes if any(k in o.name.lower() for k in ("cape", "cloak", "coat", "robe", "skirt", "scarf"))]
            bodies = [o.name for o in meshes if any(k in o.name.lower() for k in ("body", "hero", "torso", "leg"))]
            for c in cloth:
                for b in bodies:
                    if c != b and frozenset((c.lower(), b.lower())) not in ignore_set:
                        pairs.append([c, b])
            if not pairs and len(meshes) >= 2:
                pairs = [[meshes[0].name, meshes[1].name]]

    pair_reports = []
    all_passed = True
    try:
        for pair in pairs:
            oa = bpy.data.objects.get(pair[0])
            ob = bpy.data.objects.get(pair[1])
            if oa is None or ob is None or oa.type != "MESH" or ob.type != "MESH":
                continue
            colliding_frames = []
            worst_frame = -1
            max_hits = 0
            for f in range(f0, f1 + 1, frame_step):
                scene.frame_set(f)
                deps = bpy.context.evaluated_depsgraph_get()
                ea = oa.evaluated_get(deps)
                eb = ob.evaluated_get(deps)
                ta = BVHTree.FromObject(ea, deps)
                tb = BVHTree.FromObject(eb, deps)
                hits = ta.overlap(tb)
                n_hits = len(hits)
                if n_hits >= min_overlap:
                    colliding_frames.append(f)
                    if n_hits > max_hits:
                        max_hits = n_hits
                        worst_frame = f
            passed = len(colliding_frames) == 0
            if not passed:
                all_passed = False
            pair_reports.append({
                "a": oa.name,
                "b": ob.name,
                "passed": passed,
                "colliding_frames": colliding_frames,
                "worst_frame": worst_frame,
                "max_overlap_pairs": max_hits,
            })
    finally:
        if arm is not None and arm.animation_data is not None:
            arm.animation_data.action = prev_action
        scene.frame_set(prev_frame)

    return {"passed": all_passed, "action": act.name if act else "", "pairs": pair_reports}


def handle_inspect_foot_contact(args: dict[str, Any]) -> dict[str, Any]:
    action_name = args.get("action_name", "")
    l_foot = args.get("left_foot_bone", "Foot.L")
    r_foot = args.get("right_foot_bone", "Foot.R")
    ground_z = float(args.get("ground_z", 0.0))
    stance_tol_m = float(args.get("stance_tol_m", 0.045))

    arm = _get_primary_armature()
    if arm is None:
        raise RuntimeError("No Armature found in scene.")
    scene = bpy.context.scene
    prev_frame = scene.frame_current
    prev_action = arm.animation_data.action if arm.animation_data else None
    act = bpy.data.actions.get(action_name) if action_name else prev_action
    if act is None:
        raise RuntimeError(f"Action '{action_name}' not found.")

    arm.animation_data_create()
    arm.animation_data.action = act
    f0, f1 = int(act.frame_range[0]), int(act.frame_range[1])

    tracks: dict[str, list[Vector]] = {l_foot: [], r_foot: []}
    try:
        for f in range(f0, f1 + 1):
            scene.frame_set(f)
            for bn in (l_foot, r_foot):
                pos = _get_bone_world_pos(arm, bn, use_tail=True)
                if pos is not None:
                    tracks[bn].append(pos.copy())
    finally:
        arm.animation_data.action = prev_action
        scene.frame_set(prev_frame)

    foot_stats = {}
    max_pen_mm = 0.0
    strides = []
    for bn, pts in tracks.items():
        if not pts:
            continue
        zs = [p.z for p in pts]
        ys = [p.y for p in pts]
        min_z = min(zs)
        pen_mm = max(0.0, (ground_z - min_z) * 1000.0)
        max_pen_mm = max(max_pen_mm, pen_mm)
        span_y = max(ys) - min(ys)
        strides.append(span_y * 2.0)  # full two-step cycle length estimate
        stance_frames = [f0 + i for i, p in enumerate(pts) if (p.z - min_z) <= stance_tol_m]
        foot_stats[bn] = {
            "min_z_m": _safe_float(min_z),
            "max_z_m": _safe_float(max(zs)),
            "floor_penetration_mm": round(pen_mm, 2),
            "single_foot_travel_y_m": _safe_float(span_y),
            "stance_frame_count": len(stance_frames),
        }

    recommended_stride = round(sum(strides) / len(strides), 4) if strides else 0.0
    existing_extra = arm.get(f"studio_stride_{act.name}")
    return {
        "action": act.name,
        "frame_range": [f0, f1],
        "max_floor_penetration_mm": round(max_pen_mm, 2),
        "recommended_stride_extra": recommended_stride,
        "existing_stride_extra": existing_extra,
        "feet": foot_stats,
        "passed": max_pen_mm <= 18.0,
    }


def handle_inspect_weights(args: dict[str, Any]) -> dict[str, Any]:
    mesh_name = args.get("mesh_name", "")
    max_inf = int(args.get("max_influences", 4))
    targets = [bpy.data.objects[mesh_name]] if mesh_name and mesh_name in bpy.data.objects else [
        o for o in bpy.data.objects if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)
    ]
    reports = []
    all_passed = True
    for o in targets:
        unweighted = 0
        over_limit = 0
        max_b = 0
        vg_counts: dict[str, int] = {}
        vg_names = {vg.index: vg.name for vg in o.vertex_groups}
        for v in o.data.vertices:
            active = [g for g in v.groups if g.weight > 1e-4]
            c = len(active)
            if c == 0:
                unweighted += 1
            if c > max_inf:
                over_limit += 1
            if c > max_b:
                max_b = c
            for g in active:
                nm = vg_names.get(g.group, str(g.group))
                vg_counts[nm] = vg_counts.get(nm, 0) + 1
        passed = unweighted == 0 and over_limit == 0
        if not passed:
            all_passed = False
        top_bones = sorted(vg_counts.items(), key=lambda kv: kv[1], reverse=True)[:8]
        reports.append({
            "mesh": o.name,
            "vertex_count": len(o.data.vertices),
            "unweighted_verts": unweighted,
            "verts_over_limit": over_limit,
            "max_bones_per_vert": max_b,
            "top_bones": top_bones,
            "passed": passed,
        })
    return {"passed": all_passed, "max_influences": max_inf, "meshes": reports}


def handle_export_godot_glb(args: dict[str, Any]) -> dict[str, Any]:
    out_path = Path(args["output_path"]).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    obj_names = args.get("object_names") or []
    req_unit = bool(args.get("require_unit_scale", True))
    check_uv0 = bool(args.get("check_uv0", True))
    extras = args.get("extras") or {}

    if obj_names:
        targets = [bpy.data.objects[n] for n in obj_names if n in bpy.data.objects]
    else:
        targets = [o for o in bpy.data.objects if o.type in ("MESH", "ARMATURE") and not o.hide_render]

    warnings = []
    arm = _get_primary_armature()
    if req_unit:
        for o in targets:
            if o.type == "ARMATURE" and any(abs(s - 1.0) > 0.001 for s in o.scale):
                raise RuntimeError(f"Non-unit scale on armature '{o.name}': {tuple(o.scale)}. Export aborted (breaks Godot 4.7 SpringBoneSimulator3D).")
    if check_uv0:
        for o in targets:
            if o.type == "MESH" and (o.data is None or len(o.data.uv_layers) == 0):
                warnings.append(f"Mesh '{o.name}' has no UV layer (TEXCOORD_0).")
    if arm is not None and extras:
        for k, v in extras.items():
            arm[k] = v

    bpy.ops.object.select_all(action="DESELECT")
    for o in targets:
        o.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(out_path),
        use_selection=True,
        export_format="GLB",
        export_yup=True,
        export_skins=True,
        export_extras=True,
        export_animations=True,
        export_apply=False,
    )
    return {
        "status": "ok",
        "output_path": str(out_path),
        "bytes": out_path.stat().st_size,
        "exported_objects": [o.name for o in targets],
        "warnings": warnings,
    }


def handle_session_status(_args: dict[str, Any]) -> dict[str, Any]:
    return {
        "blender_version": bpy.app.version_string,
        "filepath": bpy.data.filepath,
        "objects": len(bpy.data.objects),
        "meshes": sum(1 for o in bpy.data.objects if o.type == "MESH"),
        "armatures": sum(1 for o in bpy.data.objects if o.type == "ARMATURE"),
        "checkpoints": list(_CHECKPOINTS.keys()),
    }


def _classify_props() -> dict[str, list[bpy.types.Object]]:
    """Classify weapon, sheath, and whetstone/idle-prop meshes for dossier visibility toggling."""
    sheaths: list[bpy.types.Object] = []
    whetstones: list[bpy.types.Object] = []
    left_weapons: list[bpy.types.Object] = []
    right_weapons: list[bpy.types.Object] = []
    weapon_kws = ("weapon", "dagger", "sword", "blade", "staff", "bow", "shield", "axe", "mace")
    for o in bpy.data.objects:
        if o.type != "MESH":
            continue
        nl = o.name.lower()
        pb_l = (o.parent_bone or "").lower()
        if "sheath" in nl:
            sheaths.append(o)
        elif "whetstone" in nl or "idleprop" in nl:
            whetstones.append(o)
        elif any(k in nl for k in weapon_kws):
            if "left" in nl or nl.endswith(".l") or nl.endswith("_l") or ".l" in pb_l or pb_l.endswith("_l"):
                left_weapons.append(o)
            elif "right" in nl or nl.endswith(".r") or nl.endswith("_r") or ".r" in pb_l or pb_l.endswith("_r"):
                right_weapons.append(o)
            else:
                right_weapons.append(o)
    return {
        "sheaths": sheaths,
        "whetstones": whetstones,
        "left_weapons": left_weapons,
        "right_weapons": right_weapons,
    }


def _set_prop_mode(props: dict[str, list[bpy.types.Object]], mode: str) -> None:
    def _vis(objs: list[bpy.types.Object], show: bool) -> None:
        for o in objs:
            o.hide_render = not show
            o.hide_viewport = not show

    if mode == "sheathed":
        _vis(props["left_weapons"], False)
        _vis(props["right_weapons"], False)
        _vis(props["whetstones"], False)
        _vis(props["sheaths"], True)
    elif mode == "sharpen":
        _vis(props["left_weapons"], False)
        _vis(props["right_weapons"], True)
        _vis(props["whetstones"], True)
        for o in props["sheaths"]:
            nl = o.name.lower()
            is_right = "right" in nl or nl.endswith(".r") or nl.endswith("_r") or ".r" in (o.parent_bone or "").lower()
            _vis([o], not is_right)
    elif mode == "combat":
        _vis(props["left_weapons"], True)
        _vis(props["right_weapons"], True)
        _vis(props["whetstones"], False)
        _vis(props["sheaths"], False)


def _sample_action_frames(act: bpy.types.Action, count: int) -> list[int]:
    f0, f1 = int(act.frame_range[0]), int(act.frame_range[1])
    if f1 <= f0:
        return [f0]
    if count <= 1:
        return [f0]
    return [int(round(f0 + (f1 - f0) * (i / max(1, count - 1)))) for i in range(count)]


def handle_render_character_qa_dossier(args: dict[str, Any]) -> dict[str, Any]:
    """Render 4 standardized character QA sheets (turnaround clay vs zone, 6-panel closeups, locomotion, actions)."""
    out_dir = Path(args.get("output_dir") or (_TEMP_DIR / "qa_dossier")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tile = max(200, min(640, int(args.get("tile_size", 384))))
    samples = max(4, min(64, int(args.get("samples", 12))))
    idle_clip = str(args.get("idle_clip") or "idle_short")
    loco_req = list(args.get("locomotion_clips") or ["idle_short", "walk", "run"])
    act_req = list(args.get("action_clips") or ["idle_long", "battle_idle", "slash"])

    scene = bpy.context.scene
    arm = _get_primary_armature()
    prev_frame = scene.frame_current
    prev_action = arm.animation_data.action if (arm and arm.animation_data) else None
    saved_vis = {o.name: (o.hide_render, o.hide_viewport) for o in bpy.data.objects}
    props = _classify_props()
    temp_files: list[Path] = []

    def _first_available_action() -> bpy.types.Action | None:
        if prev_action is not None:
            return prev_action
        return bpy.data.actions[0] if bpy.data.actions else None

    def _set_pose(clip_name: str, frame_frac: float = 0.0) -> bpy.types.Action | None:
        act = bpy.data.actions.get(clip_name) if clip_name else None
        if act is None:
            act = _first_available_action()
        if arm is not None and act is not None:
            arm.animation_data_create()
            arm.animation_data.action = act
            f0, f1 = int(act.frame_range[0]), int(act.frame_range[1])
            f = int(round(f0 + (f1 - f0) * max(0.0, min(1.0, frame_frac))))
            scene.frame_set(f)
        else:
            scene.frame_set(prev_frame)
        return act

    def _render_tile(cam: bpy.types.Object, tag: str) -> Path:
        tp = _TEMP_DIR / f"_dossier_{tag}.png"
        scene.render.filepath = str(tp)
        bpy.ops.render.render(write_still=True)
        temp_files.append(tp)
        return tp

    out_turnaround = out_dir / "01_turnaround_clay_vs_zone.png"
    out_closeups = out_dir / "02_closeups_6panel.png"
    out_loco = out_dir / "03_locomotion.png"
    out_actions = out_dir / "04_actions.png"

    loco_used: list[str] = []
    act_used: list[str] = []

    try:
        # Base framing on idle_clip frame 1 (sheathed)
        _set_prop_mode(props, "sheathed")
        _set_pose(idle_clip, 0.0)
        bpy.context.view_layer.update()
        full_focus, full_dist, full_lens = _resolve_region_focus("full", "")
        full_dist *= 1.06
        rig_rad = max(0.6, full_dist * 0.45)

        # 1) Turnaround: Row 0 clay, Row 1 zone_id (0, 90, 180, 270 deg)
        tt_rows: list[list[Path]] = []
        angles_tt = [0.0, 90.0, 180.0, 270.0]
        for row_name, is_clay, is_zone in (("clay", True, False), ("zone", False, True)):
            with _temp_studio_rig(full_focus, radius=rig_rad, clay=is_clay, zone_id=is_zone, include_hidden_meshes=True) as cam:
                scene.render.resolution_x = tile
                scene.render.resolution_y = tile
                if hasattr(scene.eevee, "taa_render_samples"):
                    scene.eevee.taa_render_samples = samples
                row_paths: list[Path] = []
                for idx, az in enumerate(angles_tt):
                    _aim_cam(cam, full_focus, full_dist, az, 8.0, full_lens)
                    row_paths.append(_render_tile(cam, f"tt_{row_name}_{idx}"))
                tt_rows.append(row_paths)
        _stitch_grid(tt_rows, out_turnaround)

        # 2) 2x3 Macro Zone-ID Closeups
        with _temp_studio_rig(full_focus, radius=rig_rad, clay=False, zone_id=True, include_hidden_meshes=True) as cam:
            scene.render.resolution_x = tile
            scene.render.resolution_y = tile
            if hasattr(scene.eevee, "taa_render_samples"):
                scene.eevee.taa_render_samples = samples

            _set_prop_mode(props, "sheathed")
            _set_pose(idle_clip, 0.0)
            bpy.context.view_layer.update()

            cu_row0: list[Path] = []
            for tag, region, az, el, pad in (
                ("face", "face", 0.0, 4.0, 0.95),
                ("neck_side", "neck", 80.0, 6.0, 1.05),
                ("neck_rear", "neck", 160.0, 10.0, 1.15),
            ):
                fc, dist, lens = _resolve_region_focus(region, "")
                _aim_cam(cam, fc, dist * pad, az, el, lens)
                cu_row0.append(_render_tile(cam, f"cu_{tag}"))

            cu_row1: list[Path] = []
            # Panel 4: hips/belt/baldric/sheaths
            fc, dist, lens = _resolve_region_focus("hips", "")
            _aim_cam(cam, fc, dist * 1.05, 35.0, 6.0, lens)
            cu_row1.append(_render_tile(cam, "cu_hips"))

            # Panel 5: hands gripping weapons in battle_idle (fallback slash / idle_clip)
            hand_clip = next(
                (c for c in ("battle_idle", "slash", idle_clip) if c in bpy.data.actions),
                "",
            )
            _set_prop_mode(props, "combat")
            _set_pose(hand_clip, 0.0)
            bpy.context.view_layer.update()
            p_hl = _find_bone_world_pos(arm, ("Hand.L", "hand_l")) if arm else None
            p_hr = _find_bone_world_pos(arm, ("Hand.R", "hand_r")) if arm else None
            if p_hl is not None and p_hr is not None:
                h_fc = (p_hl + p_hr) * 0.5
                h_dist = max(0.46, (p_hl - p_hr).length * 1.9)
                h_lens = 65.0
            else:
                h_fc, h_dist, h_lens = _resolve_region_focus("hands", "")
            _aim_cam(cam, h_fc, h_dist, 25.0, 12.0, h_lens)
            cu_row1.append(_render_tile(cam, "cu_hands"))

            # Panel 6: boots/ankles/laces
            _set_prop_mode(props, "sheathed")
            _set_pose(idle_clip, 0.0)
            bpy.context.view_layer.update()
            fc, dist, lens = _resolve_region_focus("boots", "")
            _aim_cam(cam, fc, dist * 1.0, 30.0, 10.0, lens)
            cu_row1.append(_render_tile(cam, "cu_boots"))

        _stitch_grid([cu_row0, cu_row1], out_closeups)

        # 3) Locomotion strip (zone_id, sheathed, Front + Side x 4 frames per clip)
        loco_clips = [c for c in loco_req if c in bpy.data.actions]
        if not loco_clips:
            fb = _first_available_action()
            if fb is not None:
                loco_clips = [fb.name]
        loco_used = list(loco_clips)
        loco_rows: list[list[Path]] = []
        with _temp_studio_rig(full_focus, radius=rig_rad, clay=False, zone_id=True, include_hidden_meshes=True) as cam:
            scene.render.resolution_x = tile
            scene.render.resolution_y = tile
            if hasattr(scene.eevee, "taa_render_samples"):
                scene.eevee.taa_render_samples = samples
            _set_prop_mode(props, "sheathed")
            for c_idx, cname in enumerate(loco_clips):
                act = bpy.data.actions.get(cname)
                if act is None or arm is None:
                    continue
                arm.animation_data_create()
                arm.animation_data.action = act
                frames = _sample_action_frames(act, 4)
                for ang_tag, az, el in (("front", 0.0, 6.0), ("side", 82.0, 6.0)):
                    _aim_cam(cam, full_focus, full_dist, az, el, full_lens)
                    row_paths = []
                    for f_idx, f in enumerate(frames):
                        scene.frame_set(f)
                        row_paths.append(_render_tile(cam, f"loco_{c_idx}_{ang_tag}_{f_idx}"))
                    loco_rows.append(row_paths)
        if loco_rows:
            _stitch_grid(loco_rows, out_loco)

        # 4) Action strip (zone_id, sharpen for idle_long else combat, Front-3/4 + Side x 4 frames per clip)
        act_clips = [c for c in act_req if c in bpy.data.actions]
        if not act_clips:
            fb = _first_available_action()
            if fb is not None:
                act_clips = [fb.name]
        act_used = list(act_clips)
        act_rows: list[list[Path]] = []
        with _temp_studio_rig(full_focus, radius=rig_rad, clay=False, zone_id=True, include_hidden_meshes=True) as cam:
            scene.render.resolution_x = tile
            scene.render.resolution_y = tile
            if hasattr(scene.eevee, "taa_render_samples"):
                scene.eevee.taa_render_samples = samples
            for c_idx, cname in enumerate(act_clips):
                act = bpy.data.actions.get(cname)
                if act is None or arm is None:
                    continue
                _set_prop_mode(props, "sharpen" if "idle_long" in cname.lower() else "combat")
                arm.animation_data_create()
                arm.animation_data.action = act
                frames = _sample_action_frames(act, 4)
                for ang_tag, az, el in (("f34", 35.0, 8.0), ("side", 82.0, 6.0)):
                    _aim_cam(cam, full_focus, full_dist, az, el, full_lens)
                    row_paths = []
                    for f_idx, f in enumerate(frames):
                        scene.frame_set(f)
                        row_paths.append(_render_tile(cam, f"act_{c_idx}_{ang_tag}_{f_idx}"))
                    act_rows.append(row_paths)
        if act_rows:
            _stitch_grid(act_rows, out_actions)
    finally:
        for tp in temp_files:
            tp.unlink(missing_ok=True)
        for name, (hr, hv) in saved_vis.items():
            o = bpy.data.objects.get(name)
            if o is not None:
                o.hide_render = hr
                o.hide_viewport = hv
        if arm is not None and arm.animation_data is not None:
            arm.animation_data.action = prev_action
        scene.frame_set(prev_frame)

    return {
        "status": "ok",
        "output_dir": str(out_dir),
        "sheets": {
            "turnaround": str(out_turnaround),
            "closeups": str(out_closeups),
            "locomotion": str(out_loco),
            "actions": str(out_actions),
        },
        "locomotion_clips": loco_used,
        "action_clips": act_used,
    }


def _percentile(vals: list[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    pos = max(0.0, min(1.0, q)) * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return s[lo]
    t = pos - lo
    return s[lo] * (1.0 - t) + s[hi] * t


def handle_audit_character_rig(_args: dict[str, Any]) -> dict[str, Any]:
    """Audit heroic proportions, hand ratio, stance width, elbow weight band, sheath Z bounds, spine lean, idle foot drift, and garment attachment gaps."""
    arm = _get_primary_armature()
    if arm is None:
        raise RuntimeError("No Armature found in scene.")

    scene = bpy.context.scene
    prev_frame = scene.frame_current
    prev_action = arm.animation_data.action if arm.animation_data else None

    try:
        objs = _visible_renderable_objs()
        body_candidates = [o for o in objs if o.type == "MESH" and any(k in o.name.lower() for k in ("skin", "body", "hero"))]
        primary_body = body_candidates[0] if body_candidates else None
        mins, maxs, _ = _world_aabb(body_candidates if body_candidates else objs)
        height_m = max(0.05, float(maxs.z - mins.z))

        head_bn = _find_bone_name(arm, ("Head", "head"))
        head_h = 0.0
        # Measure anatomical chin-to-crown head height from Head-weighted vertices first
        if head_bn and primary_body is not None:
            hvg = primary_body.vertex_groups.get(head_bn)
            if hvg is not None:
                idx = hvg.index
                mw = primary_body.matrix_world
                hzs = [
                    (mw @ v.co).z
                    for v in primary_body.data.vertices
                    for g in v.groups
                    if g.group == idx and g.weight >= 0.65
                ]
                if len(hzs) >= 20:
                    head_h = float(max(hzs) - min(hzs))
        if head_h < 0.05 and head_bn:
            hb = arm.data.bones[head_bn]
            head_h = float(((arm.matrix_world @ hb.tail_local) - (arm.matrix_world @ hb.head_local)).length) * 1.42
        if head_h < 0.05:
            head_h = height_m / 6.5
        heads_tall = height_m / max(1e-4, head_h)

        issues: list[str] = []
        heads_ok = 5.6 <= heads_tall <= 7.4
        if not heads_ok:
            issues.append(f"heads_tall={heads_tall:.2f} outside [5.6, 7.4]")

        # Hand-to-head ratio across all visible meshes (catches oven-mitt gloves)
        hand_spans: list[float] = []
        for side_cands in (("Hand.L", "hand_l"), ("Hand.R", "hand_r")):
            h_bn = _find_bone_name(arm, side_cands)
            if not h_bn:
                continue
            pts: list[Vector] = []
            for o in objs:
                if o.type != "MESH" or o.data is None:
                    continue
                vg = o.vertex_groups.get(h_bn)
                if vg is None:
                    continue
                idx = vg.index
                mw = o.matrix_world
                for v in o.data.vertices:
                    for g in v.groups:
                        if g.group == idx and g.weight >= 0.5:
                            pts.append(mw @ v.co)
                            break
            if len(pts) >= 4:
                span = max(
                    max(p.x for p in pts) - min(p.x for p in pts),
                    max(p.y for p in pts) - min(p.y for p in pts),
                    max(p.z for p in pts) - min(p.z for p in pts),
                )
                hand_spans.append(float(span))
        hand_to_head_ratio = (max(hand_spans) / max(1e-4, head_h)) if hand_spans else 0.0
        hand_ok = (hand_to_head_ratio <= 1.08) if hand_spans else True
        if not hand_ok:
            issues.append(f"hand_to_head_ratio={hand_to_head_ratio:.2f} > 1.08 (oversized hands/gloves)")

        # Stance ratio: ankle separation / shoulder separation (catches bow-legged stances)
        ankle_l = _find_bone_name(arm, ("Foot.L", "foot_l"))
        ankle_r = _find_bone_name(arm, ("Foot.R", "foot_r"))
        shld_l = _find_bone_name(arm, ("UpperArm.L", "upperarm_l"))
        shld_r = _find_bone_name(arm, ("UpperArm.R", "upperarm_r"))
        stance_ratio = 0.0
        stance_ok = True
        if ankle_l and ankle_r and shld_l and shld_r:
            ax = abs((arm.matrix_world @ arm.data.bones[ankle_l].head_local).x - (arm.matrix_world @ arm.data.bones[ankle_r].head_local).x)
            sx = abs((arm.matrix_world @ arm.data.bones[shld_l].head_local).x - (arm.matrix_world @ arm.data.bones[shld_r].head_local).x)
            stance_ratio = ax / max(1e-4, sx)
            stance_ok = stance_ratio <= 0.65
            if not stance_ok:
                issues.append(f"stance_ratio={stance_ratio:.2f} > 0.65 (bow-legged stance)")

        # Elbow weight transition band width (catches smeared rubber-band ARMATURE_AUTO weights)
        elbow_bands: dict[str, float] = {}
        elbow_ok = True
        if primary_body is not None:
            mw = primary_body.matrix_world
            for label, u_cands, l_cands in (
                ("L", ("UpperArm.L", "upperarm_l"), ("LowerArm.L", "lowerarm_l")),
                ("R", ("UpperArm.R", "upperarm_r"), ("LowerArm.R", "lowerarm_r")),
            ):
                u_bn = _find_bone_name(arm, u_cands)
                l_bn = _find_bone_name(arm, l_cands)
                if not u_bn or not l_bn:
                    continue
                vu = primary_body.vertex_groups.get(u_bn)
                vl = primary_body.vertex_groups.get(l_bn)
                if not vu or not vl:
                    continue
                p_sh = arm.matrix_world @ arm.data.bones[u_bn].head_local
                p_wr = arm.matrix_world @ arm.data.bones[l_bn].tail_local
                axis = (p_wr - p_sh)
                if axis.length < 1e-4:
                    continue
                axis.normalize()
                projs: list[float] = []
                iu, il = vu.index, vl.index
                for v in primary_body.data.vertices:
                    wu = 0.0
                    wl = 0.0
                    for g in v.groups:
                        if g.group == iu:
                            wu = g.weight
                        elif g.group == il:
                            wl = g.weight
                    if wu > 0.08 and wl > 0.08:
                        projs.append(float(((mw @ v.co) - p_sh).dot(axis)))
                if projs:
                    band = max(projs) - min(projs)
                    elbow_bands[label] = _safe_float(band)
                    if band > 0.11:
                        elbow_ok = False
                        issues.append(f"elbow_weight_band_{label}={band:.3f}m > 0.11m (rubber-band elbow blend)")

        # Sheath Z check (catches sheaths hanging down by knees/shins)
        sheath_checks = []
        sheath_ok = True
        for o in objs:
            if "sheath" in o.name.lower():
                _, omax, ok = _world_aabb([o])
                if ok:
                    ratio = float((omax.z - mins.z) / height_m)
                    s_pass = 0.42 <= ratio <= 0.72
                    if not s_pass:
                        sheath_ok = False
                        issues.append(f"{o.name} max_z/height={ratio:.2f} outside [0.42, 0.72]")
                    sheath_checks.append({"mesh": o.name, "max_z_ratio": _safe_float(ratio), "passed": s_pass})

        # Check A: Spine uprightness on idle_short (<= 8.0 deg) and walk (<= 12.0 deg)
        hips_bn = _find_bone_name(arm, ("Hips", "pelvis", "hips"))
        chest_bn = _find_bone_name(arm, ("UpperChest", "Chest", "spine_03", "spine_02"))
        spine_lean_deg: dict[str, float] = {}
        spine_lean_ok = True
        if hips_bn and chest_bn:
            for clip_name, limit_deg in (("idle_short", 8.0), ("walk", 12.0)):
                act = bpy.data.actions.get(clip_name)
                if act is None:
                    continue
                arm.animation_data_create()
                arm.animation_data.action = act
                frames = _sample_action_frames(act, 8)
                max_deg = 0.0
                for f in frames:
                    scene.frame_set(f)
                    p_h = _get_bone_world_pos(arm, hips_bn)
                    p_c = _get_bone_world_pos(arm, chest_bn)
                    if p_h is None or p_c is None:
                        continue
                    vec = p_c - p_h
                    if vec.length < 1e-4:
                        continue
                    cos_z = max(-1.0, min(1.0, vec.normalized().z))
                    deg = math.degrees(math.acos(cos_z))
                    if deg > max_deg:
                        max_deg = deg
                spine_lean_deg[clip_name] = _safe_float(max_deg)
                if max_deg > limit_deg:
                    spine_lean_ok = False
                    issues.append(f"spine_lean_deg[{clip_name}]={max_deg:.2f}deg > {limit_deg:.1f}deg")

        # Check B: Idle foot stability on idle_short and idle_long (<= 0.030 m)
        idle_foot_drift_m: dict[str, float] = {}
        idle_foot_ok = True
        for clip_name in ("idle_short", "idle_long"):
            act = bpy.data.actions.get(clip_name)
            if act is None or (not ankle_l and not ankle_r):
                continue
            arm.animation_data_create()
            arm.animation_data.action = act
            frames = _sample_action_frames(act, 16)
            base_pos: dict[str, Vector] = {}
            max_drift = 0.0
            for idx, f in enumerate(frames):
                scene.frame_set(f)
                for bn in (ankle_l, ankle_r):
                    if not bn:
                        continue
                    pos = _get_bone_world_pos(arm, bn)
                    if pos is None:
                        continue
                    if idx == 0:
                        base_pos[bn] = pos.copy()
                    elif bn in base_pos:
                        d = (pos - base_pos[bn]).length
                        if d > max_drift:
                            max_drift = d
            idle_foot_drift_m[clip_name] = _safe_float(max_drift)
            if max_drift > 0.030:
                idle_foot_ok = False
                issues.append(f"idle_foot_drift_m[{clip_name}]={max_drift:.4f}m > 0.030m")

        # Check C: Garment attachment gap (belt inner ring <= 0.030 m, cape top row <= 0.035 m)
        garment_attachment_gap_m: dict[str, float] = {}
        garment_gap_ok = True
        idle_act = bpy.data.actions.get("idle_short")
        if idle_act is not None:
            arm.animation_data_create()
            arm.animation_data.action = idle_act
            scene.frame_set(int(idle_act.frame_range[0]))
        else:
            scene.frame_set(prev_frame)
        bpy.context.view_layer.update()
        deps = bpy.context.evaluated_depsgraph_get()

        torso_kws = ("tunic", "jerkin", "shirt", "robe", "armor", "skin", "body", "hero")
        exclude_kws = ("belt", "cape", "cloak", "hood", "weapon", "sheath", "eye")
        torso_verts: list[Vector] = []
        torso_polys: list[tuple[int, ...]] = []
        for o in _visible_renderable_objs():
            if o.type != "MESH" or o.data is None:
                continue
            nl = o.name.lower()
            if any(k in nl for k in exclude_kws) or not any(k in nl for k in torso_kws):
                continue
            ev = o.evaluated_get(deps)
            mesh = ev.to_mesh()
            try:
                mw = ev.matrix_world
                offset = len(torso_verts)
                torso_verts.extend(mw @ v.co for v in mesh.vertices)
                for poly in mesh.polygons:
                    if len(poly.vertices) >= 3:
                        torso_polys.append(tuple(offset + vi for vi in poly.vertices))
            finally:
                ev.to_mesh_clear()

        torso_bvh = BVHTree.FromPolygons(torso_verts, torso_polys) if (torso_verts and torso_polys) else None
        if torso_bvh is not None:
            belt_objs = [o for o in _visible_renderable_objs() if o.type == "MESH" and "belt" in o.name.lower()]
            if belt_objs:
                b_pts: list[Vector] = []
                for o in belt_objs:
                    ev = o.evaluated_get(deps)
                    mesh = ev.to_mesh()
                    try:
                        mw = ev.matrix_world
                        b_pts.extend(mw @ v.co for v in mesh.vertices)
                    finally:
                        ev.to_mesh_clear()
                if b_pts:
                    med_z = _percentile([p.z for p in b_pts], 0.5)
                    band_pts = [p for p in b_pts if abs(p.z - med_z) <= 0.055]
                    if band_pts:
                        cx = sum(p.x for p in band_pts) / len(band_pts)
                        cy = sum(p.y for p in band_pts) / len(band_pts)
                        sectors: list[list[float]] = [[] for _ in range(8)]
                        for p in band_pts:
                            ang = math.atan2(p.y - cy, p.x - cx)
                            s_idx = int(((ang + math.pi) / (2.0 * math.pi)) * 8.0) % 8
                            _loc, _norm, _fidx, dist = torso_bvh.find_nearest(p)
                            if dist is not None:
                                sectors[s_idx].append(float(dist))
                        sector_vals = [_percentile(s, 0.15) for s in sectors if s]
                        if sector_vals:
                            belt_gap = max(sector_vals)
                            garment_attachment_gap_m["belt_inner_gap_m"] = _safe_float(belt_gap)
                            if belt_gap > 0.030:
                                garment_gap_ok = False
                                issues.append(f"belt_inner_gap_m={belt_gap:.4f}m > 0.030m")

            cape_objs = [
                o for o in _visible_renderable_objs()
                if o.type == "MESH"
                and ("cape" in o.name.lower() or "cloak" in o.name.lower())
                and "hood" not in o.name.lower()
                and "capelet" not in o.name.lower()
            ]
            if cape_objs:
                c_pts: list[Vector] = []
                for o in cape_objs:
                    ev = o.evaluated_get(deps)
                    mesh = ev.to_mesh()
                    try:
                        mw = ev.matrix_world
                        c_pts.extend(mw @ v.co for v in mesh.vertices)
                    finally:
                        ev.to_mesh_clear()
                if c_pts:
                    z_max = max(p.z for p in c_pts)
                    top_pts = [p for p in c_pts if p.z >= z_max - 0.035]
                    dists: list[float] = []
                    for p in top_pts:
                        _loc, _norm, _fidx, dist = torso_bvh.find_nearest(p)
                        if dist is not None:
                            dists.append(float(dist))
                    if dists:
                        cape_gap = _percentile(dists, 0.75) if len(dists) >= 4 else max(dists)
                        garment_attachment_gap_m["cape_top_gap_m"] = _safe_float(cape_gap)
                        if cape_gap > 0.035:
                            garment_gap_ok = False
                            issues.append(f"cape_top_gap_m={cape_gap:.4f}m > 0.035m")

        passed = (
            heads_ok
            and hand_ok
            and stance_ok
            and elbow_ok
            and sheath_ok
            and spine_lean_ok
            and idle_foot_ok
            and garment_gap_ok
        )
        return {
            "passed": passed,
            "height_m": _safe_float(height_m),
            "head_height_m": _safe_float(head_h),
            "heads_tall": _safe_float(heads_tall),
            "heads_ok": heads_ok,
            "hand_to_head_ratio": _safe_float(hand_to_head_ratio),
            "hand_ok": hand_ok,
            "stance_ratio": _safe_float(stance_ratio),
            "stance_ok": stance_ok,
            "elbow_weight_band_m": elbow_bands,
            "elbow_ok": elbow_ok,
            "sheath_socket_check": sheath_checks,
            "sheath_ok": sheath_ok,
            "spine_lean_deg": spine_lean_deg,
            "spine_lean_ok": spine_lean_ok,
            "idle_foot_drift_m": idle_foot_drift_m,
            "idle_foot_ok": idle_foot_ok,
            "garment_attachment_gap_m": garment_attachment_gap_m,
            "garment_gap_ok": garment_gap_ok,
            "issues": issues,
        }
    finally:
        if arm is not None and arm.animation_data is not None:
            arm.animation_data.action = prev_action
        scene.frame_set(prev_frame)


DISPATCH = {
    "session_status": handle_session_status,
    "scene_open": handle_scene_open,
    "scene_save": handle_scene_save,
    "undo_checkpoint": handle_undo_checkpoint,
    "scene_inspect": handle_scene_inspect,
    "run_blender_python": handle_run_blender_python,
    "render_closeup": handle_render_closeup,
    "render_turntable": handle_render_turntable,
    "render_anim_contact_sheet": handle_render_anim_contact_sheet,
    "render_character_qa_dossier": handle_render_character_qa_dossier,
    "check_clipping": handle_check_clipping,
    "inspect_foot_contact": handle_inspect_foot_contact,
    "inspect_weights": handle_inspect_weights,
    "audit_character_rig": handle_audit_character_rig,
    "export_godot_glb": handle_export_godot_glb,
}


def execute_command(cmd: str, args: dict[str, Any]) -> dict[str, Any]:
    fn = DISPATCH.get(cmd)
    if fn is None:
        return {"ok": False, "error": f"Unknown command: {cmd}"}
    try:
        data = fn(args or {})
        return {"ok": True, "data": data}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "traceback": traceback.format_exc()[-2500:]}


def run_headless_server(host: str, port: int) -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(4)
    bound_port = srv.getsockname()[1]
    print(f"STUDIO_BLENDER_WORKER_READY port={bound_port}", flush=True)

    running = True
    while running:
        conn, _addr = srv.accept()
        with conn:
            buf = b""
            while running:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    req = json.loads(line.decode("utf-8"))
                    cmd = req.get("cmd", "")
                    if cmd == "__shutdown__":
                        conn.sendall((json.dumps({"ok": True, "data": {"shutdown": True}}) + "\n").encode("utf-8"))
                        running = False
                        break
                    resp = execute_command(cmd, req.get("args") or {})
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
    srv.close()


# Live GUI bridge helper used by studio_blender_bridge addon
_LIVE_QUEUE: queue.Queue[tuple[str, dict[str, Any], queue.Queue[dict[str, Any]]]] = queue.Queue()
_LIVE_SERVER: dict[str, Any] = {"running": False, "sock": None, "thread": None, "port": 9876}


def _live_timer_pump() -> float | None:
    if not _LIVE_SERVER["running"]:
        return None
    while True:
        try:
            cmd, args, reply_q = _LIVE_QUEUE.get_nowait()
        except queue.Empty:
            break
        reply_q.put(execute_command(cmd, args))
    return 0.05


def start_live_bridge(host: str = "127.0.0.1", port: int = 9876) -> int:
    if _LIVE_SERVER["running"]:
        return int(_LIVE_SERVER["port"])
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(4)
    srv.settimeout(0.5)
    bound_port = srv.getsockname()[1]
    _LIVE_SERVER.update({"running": True, "sock": srv, "port": bound_port})

    def _accept_loop() -> None:
        while _LIVE_SERVER["running"]:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                buf = b""
                while _LIVE_SERVER["running"]:
                    try:
                        chunk = conn.recv(65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        if not line.strip():
                            continue
                        req = json.loads(line.decode("utf-8"))
                        cmd = req.get("cmd", "")
                        if cmd == "__shutdown__":
                            conn.sendall((json.dumps({"ok": True, "data": {"disconnected": True}}) + "\n").encode("utf-8"))
                            break
                        rq: queue.Queue[dict[str, Any]] = queue.Queue()
                        _LIVE_QUEUE.put((cmd, req.get("args") or {}, rq))
                        resp = rq.get(timeout=120.0)
                        conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))

    t = threading.Thread(target=_accept_loop, daemon=True)
    t.start()
    _LIVE_SERVER["thread"] = t
    bpy.app.timers.register(_live_timer_pump, persistent=True)
    return bound_port


def stop_live_bridge() -> None:
    _LIVE_SERVER["running"] = False
    sock = _LIVE_SERVER.get("sock")
    if sock is not None:
        try:
            sock.close()
        except OSError:
            pass
    _LIVE_SERVER["sock"] = None


def _parse_cli() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--mode", default="headless")
    return p.parse_args(argv)


if __name__ == "__main__":
    ns = _parse_cli()
    run_headless_server(ns.host, ns.port)
