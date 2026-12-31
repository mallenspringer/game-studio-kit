"""Spike 1: Generate 3 CC0 MPFB2 base meshes morphed to Option A heroic tabletop proportions.

Outputs:
  assets/character_kit/base_meshes/heroic_male_base.blend
  assets/character_kit/base_meshes/heroic_female_base.blend
  assets/character_kit/base_meshes/heroic_rogue_base.blend
  assets/character_kit/rd_spikes/out/spike01_full_turntable.png
  assets/character_kit/rd_spikes/out/spike01_face_closeup.png
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from mpfb_common import (
    BASE_MESHES_DIR,
    HERO_WORLD_HEIGHT_M,
    OUT_DIR,
    aim_camera,
    ensure_dirs,
    get_vgroup_centroid,
    import_mpfb,
    make_grey_resin_material,
    reset_empty_scene,
    setup_studio_raking_lights,
    stitch_images_horizontal,
    world_aabb,
)


def _load_mpfb_services():
    mpfb = import_mpfb()
    base = mpfb.__name__
    HumanService = importlib.import_module(f"{base}.services.humanservice").HumanService
    TargetService = importlib.import_module(f"{base}.services.targetservice").TargetService
    return HumanService, TargetService


def _get_and_remove_helper_geometry(obj: bpy.types.Object) -> dict[str, Vector]:
    """Capture eyeball centers from helper-l-eye/r-eye (exact socket center), then delete helper shells."""
    eye_centers: dict[str, Vector] = {}
    for key, vgn in (("eye_left_pos", "helper-l-eye"), ("eye_right_pos", "helper-r-eye")):
        c = get_vgroup_centroid(obj, vgn)
        if c is not None:
            eye_centers[key] = c

    remove_indices = set()
    for gname in ("HelperGeometry", "JointCubes"):
        vg = obj.vertex_groups.get(gname)
        if vg is not None:
            remove_indices.add(vg.index)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    deform = bm.verts.layers.deform.active
    to_del = []
    if deform is not None:
        for v in bm.verts:
            d = v[deform]
            if any(idx in d and d[idx] > 0.5 for idx in remove_indices):
                to_del.append(v)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="VERTS")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return eye_centers


def _add_eyes(body: bpy.types.Object, radius: float = 0.0145) -> bpy.types.Object:
    """Add crisp spherical eyeball inserts inside the MPFB2 eye sockets."""
    bm = bmesh.new()
    for key in ("eye_left_pos", "eye_right_pos"):
        pos = body.get(key)
        if pos is None:
            continue
        p = Vector((pos[0], pos[1], pos[2]))
        mat = bpy.data.objects.new("_tmp", None)
        res = bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=14, radius=radius)
        for v in res["verts"]:
            v.co += p
        bpy.data.objects.remove(mat)
    mesh = bpy.data.meshes.new("EyesMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    eyes = bpy.data.objects.new("Eyes", mesh)
    bpy.context.scene.collection.objects.link(eyes)
    eye_mat = bpy.data.materials.new("StudioEyeResin")
    eye_mat.use_nodes = True
    bsdf = eye_mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.72, 0.73, 0.75, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.18
    eyes.data.materials.append(eye_mat)
    eyes.parent = body
    return eyes


def _apply_heroic_proportion_morph(
    obj: bpy.types.Object,
    eye_centers: dict[str, Vector],
    head_scale: float = 1.13,
    hand_scale: float = 1.12,
    foot_scale: float = 1.07,
) -> dict[str, Vector]:
    """Option A heroic 32mm tabletop proportions while preserving realistic facial planes."""
    neck = get_vgroup_centroid(obj, "joint-neck")
    l_hand = get_vgroup_centroid(obj, "joint-l-hand")
    r_hand = get_vgroup_centroid(obj, "joint-r-hand")
    l_ankle = get_vgroup_centroid(obj, "joint-l-ankle")
    r_ankle = get_vgroup_centroid(obj, "joint-r-ankle")

    def smooth01(x: float) -> float:
        x = max(0.0, min(1.0, x))
        return x * x * (3.0 - 2.0 * x)

    def morph_point(p: Vector) -> Vector:
        p = p.copy()
        if neck is not None and p.z > neck.z - 0.03:
            w = smooth01((p.z - (neck.z - 0.03)) / 0.085)
            delta = p - neck
            p = neck + delta * (1.0 + (head_scale - 1.0) * w)
        for hc in (l_hand, r_hand):
            if hc is not None:
                d = (p - hc).length
                if d < 0.14:
                    w = smooth01(1.0 - d / 0.14)
                    p = hc + (p - hc) * (1.0 + (hand_scale - 1.0) * w)
        for fc in (l_ankle, r_ankle):
            if fc is not None and p.z < fc.z + 0.05:
                d = (p - fc).length
                if d < 0.22:
                    w = smooth01(1.0 - d / 0.22)
                    p = fc + (p - fc) * (1.0 + (foot_scale - 1.0) * w)
        return p

    for v in obj.data.vertices:
        v.co = morph_point(v.co)
    obj.data.update()
    return {k: morph_point(pos) for k, pos in eye_centers.items()}


def _normalize_to_exact_height(
    obj: bpy.types.Object,
    eye_centers: dict[str, Vector],
    target_height: float = HERO_WORLD_HEIGHT_M,
) -> tuple[float, float, dict[str, Vector]]:
    """Scale uniformly to exact Godot world height with feet grounded at Z = 0.0."""
    bpy.context.view_layer.update()
    mins, maxs = world_aabb([obj])
    raw_h = max(0.01, maxs.z - mins.z)
    scale = target_height / raw_h
    obj.scale = (1.0, 1.0, 1.0)
    center_xy = Vector(((mins.x + maxs.x) * 0.5, (mins.y + maxs.y) * 0.5, mins.z))
    for v in obj.data.vertices:
        v.co = (v.co - center_xy) * scale
    obj.location = (0.0, 0.0, 0.0)
    obj.data.update()
    bpy.context.view_layer.update()
    mins2, maxs2 = world_aabb([obj])
    scaled_eyes = {k: (pos - center_xy) * scale for k, pos in eye_centers.items()}
    return mins2.z, maxs2.z - mins2.z, scaled_eyes


def _build_base_mesh(
    out_blend: Path,
    gender: float,
    muscle: float,
    weight: float,
    proportions: float,
    head_scale: float,
    hand_scale: float,
    foot_scale: float,
) -> tuple[bpy.types.Object, bpy.types.Object]:
    reset_empty_scene("BLENDER_EEVEE")
    HumanService, TargetService = _load_mpfb_services()
    human = HumanService.create_human()
    human.name = "HeroBody"

    # Set parametric CC0 macro targets via MPFB2 macro info dict
    macro = TargetService.get_default_macro_info_dict()
    macro["gender"] = gender
    macro["age"] = 0.52
    macro["muscle"] = muscle
    macro["weight"] = weight
    macro["proportions"] = proportions
    macro["cupsize"] = 0.25 if gender < 0.5 else 0.0
    macro["firmness"] = 0.65
    mpfb = import_mpfb()
    HumanObjectProperties = importlib.import_module(f"{mpfb.__name__}.entities.objectproperties").HumanObjectProperties
    for k in ("gender", "age", "muscle", "weight", "proportions", "cupsize", "firmness"):
        HumanObjectProperties.set_value(k, float(macro[k]), entity_reference=human)
    TargetService.reapply_macro_details(human)
    TargetService.bake_targets(human)

    # Capture anatomical joint centroids for Spike 3 armature BEFORE deleting HelperGeometry!
    landmarks: dict[str, list[float]] = {}
    eye_centers = _get_and_remove_helper_geometry(human)
    eye_centers = _apply_heroic_proportion_morph(human, eye_centers, head_scale=head_scale, hand_scale=hand_scale, foot_scale=foot_scale)
    min_z, height, eye_centers = _normalize_to_exact_height(human, eye_centers, HERO_WORLD_HEIGHT_M)

    for key, pos in eye_centers.items():
        human[key] = [float(pos.x), float(pos.y), float(pos.z)]
    human["studio_target_height_m"] = float(HERO_WORLD_HEIGHT_M)

    eyes = _add_eyes(human, radius=0.0155)
    resin = make_grey_resin_material()
    human.data.materials.clear()
    human.data.materials.append(resin)
    for p in human.data.polygons:
        p.use_smooth = True

    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    print(
        f"[SPIKE1] Saved {out_blend.name}: verts={len(human.data.vertices)}, "
        f"faces={len(human.data.polygons)}, min_z={min_z:.5f}, height={height:.4f}m"
    )
    return human, eyes


def _render_proofs(body: bpy.types.Object, eyes: bpy.types.Object) -> None:
    scene = bpy.context.scene
    mins, maxs = world_aabb([body, eyes])
    center = (mins + maxs) * 0.5
    height = maxs.z - mins.z

    setup_studio_raking_lights(center, radius=height * 0.72)
    cam_data = bpy.data.cameras.new("ProofCam")
    cam = bpy.data.objects.new("ProofCam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam

    # 1. Full turntable strip (Front, 3/4, Side, Back)
    scene.render.resolution_x = 440
    scene.render.resolution_y = 600
    scene.eevee.taa_render_samples = 24
    tile_paths = []
    for idx, az in enumerate((0.0, 38.0, 90.0, 180.0)):
        aim_camera(cam, center, distance=height * 1.95, azimuth_deg=az, elevation_deg=7.0, lens_mm=58.0)
        tp = OUT_DIR / f"_spike01_tile_{idx}.png"
        scene.render.filepath = str(tp)
        bpy.ops.render.render(write_still=True)
        tile_paths.append(tp)
    strip_out = OUT_DIR / "spike01_full_turntable.png"
    stitch_images_horizontal(tile_paths, strip_out)
    for tp in tile_paths:
        tp.unlink(missing_ok=True)

    # 2. Face close-up (front + 3/4 stitched)
    head_c = get_vgroup_centroid(body, "joint-head")
    face_target = Vector((0.0, -0.02, head_c.z if head_c is not None else maxs.z - 0.14))
    scene.render.resolution_x = 512
    scene.render.resolution_y = 512
    face_tiles = []
    for idx, az in enumerate((0.0, 32.0)):
        aim_camera(cam, face_target, distance=0.58, azimuth_deg=az, elevation_deg=4.0, lens_mm=85.0)
        tp = OUT_DIR / f"_spike01_face_{idx}.png"
        scene.render.filepath = str(tp)
        bpy.ops.render.render(write_still=True)
        face_tiles.append(tp)
    face_out = OUT_DIR / "spike01_face_closeup.png"
    stitch_images_horizontal(face_tiles, face_out)
    for tp in face_tiles:
        tp.unlink(missing_ok=True)
    print(f"[SPIKE1] Rendered {strip_out} and {face_out}")


def main() -> None:
    ensure_dirs()
    _build_base_mesh(
        BASE_MESHES_DIR / "heroic_male_base.blend",
        gender=1.0, muscle=0.72, weight=0.48, proportions=0.60,
        head_scale=1.12, hand_scale=1.12, foot_scale=1.07,
    )
    _build_base_mesh(
        BASE_MESHES_DIR / "heroic_female_base.blend",
        gender=0.0, muscle=0.56, weight=0.46, proportions=0.58,
        head_scale=1.12, hand_scale=1.10, foot_scale=1.06,
    )
    rogue, eyes = _build_base_mesh(
        BASE_MESHES_DIR / "heroic_rogue_base.blend",
        gender=0.82, muscle=0.68, weight=0.38, proportions=0.58,
        head_scale=1.13, hand_scale=1.14, foot_scale=1.08,
    )
    _render_proofs(rogue, eyes)


if __name__ == "__main__":
    main()
