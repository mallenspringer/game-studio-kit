"""Native MPFB2 `game_engine` heroic rig builder with artist-painted weights (v3).

Replaces custom ARMATURE_AUTO skinning with MPFB2's built-in `game_engine` skeleton
and artist-authored `weights.game_engine.json`, normalized to exact unscaled 1.52 m
Godot 4.7 height with:
  - Realistic heroic proportions (~6.5 heads, natural hand/foot scale — NO oven mitts)
  - Canonical `SkeletonProfileHumanoid`-compatible bone renaming (preserving all 30 finger bones)
  - 3x4 `Cape_{L,C,R}_01..04` spring-bone grid parented to `UpperChest`
  - Tail-anchored `WeaponSocket.L/.R` (palm center) & `SheathSocket.L/.R` (outer hip/belt)
"""

from __future__ import annotations

import importlib
import math
from pathlib import Path
from typing import Iterable

import bmesh
import bpy
from mathutils import Matrix, Vector

STUDIO_HERO_HEIGHT_M = 1.52

MPFB_TO_CANONICAL_BONES: dict[str, str] = {
    "pelvis": "Hips",
    "spine_01": "Spine",
    "spine_02": "Chest",
    "spine_03": "UpperChest",
    "neck_01": "Neck",
    "head": "Head",
    "clavicle_l": "Shoulder.L",
    "clavicle_r": "Shoulder.R",
    "upperarm_l": "UpperArm.L",
    "upperarm_r": "UpperArm.R",
    "lowerarm_l": "LowerArm.L",
    "lowerarm_r": "LowerArm.R",
    "hand_l": "Hand.L",
    "hand_r": "Hand.R",
    "thigh_l": "UpperLeg.L",
    "thigh_r": "UpperLeg.R",
    "calf_l": "LowerLeg.L",
    "calf_r": "LowerLeg.R",
    "foot_l": "Foot.L",
    "foot_r": "Foot.R",
    "ball_l": "Toes.L",
    "ball_r": "Toes.R",
}


def import_mpfb():
    for mod_name in ("bl_ext.user_default.mpfb", "bl_ext.blender_org.mpfb", "mpfb"):
        try:
            return importlib.import_module(mod_name)
        except ModuleNotFoundError:
            continue
    raise RuntimeError("MPFB2 extension is not installed or enabled in Blender.")


def _vgroup_centroid(obj: bpy.types.Object, vg_name: str) -> Vector | None:
    vg = obj.vertex_groups.get(vg_name)
    if vg is None:
        return None
    idx = vg.index
    acc = Vector((0.0, 0.0, 0.0))
    tw = 0.0
    mw = obj.matrix_world
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group == idx and g.weight > 0.01:
                acc += (mw @ v.co) * g.weight
                tw += g.weight
                break
    return (acc / tw) if tw > 1e-6 else None


def _world_aabb(objs: Iterable[bpy.types.Object]) -> tuple[Vector, Vector]:
    mins = Vector((1e9, 1e9, 1e9))
    maxs = Vector((-1e9, -1e9, -1e9))
    found = False
    deps = bpy.context.evaluated_depsgraph_get()
    for obj in objs:
        if obj.type != "MESH":
            continue
        ev = obj.evaluated_get(deps)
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
        return Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, STUDIO_HERO_HEIGHT_M))
    return mins, maxs


def _ensure_uv_layer(mesh_obj: bpy.types.Object) -> None:
    if mesh_obj.data is not None and len(mesh_obj.data.uv_layers) == 0:
        bm = bmesh.new()
        bm.from_mesh(mesh_obj.data)
        uv_layer = bm.loops.layers.uv.new("UVMap")
        mins, maxs = _world_aabb([mesh_obj])
        dx = max(1e-4, maxs.x - mins.x)
        dz = max(1e-4, maxs.z - mins.z)
        for f in bm.faces:
            for loop in f.loops:
                co = loop.vert.co
                loop[uv_layer].uv = ((co.x - mins.x) / dx, (co.z - mins.z) / dz)
        bm.to_mesh(mesh_obj.data)
        bm.free()


def _make_grey_resin_mat(name: str = "StudioGreyResin") -> bpy.types.Material:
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


def _build_eyes(eye_centers: dict[str, Vector], radius: float = 0.0138) -> bpy.types.Object:
    bm = bmesh.new()
    for key in ("eye_left_pos", "eye_right_pos"):
        p = eye_centers.get(key)
        if p is None:
            continue
        res = bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=14, radius=radius)
        for v in res["verts"]:
            v.co += p
    mesh = bpy.data.meshes.new("EyesMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    eyes = bpy.data.objects.new("Eyes", mesh)
    bpy.context.scene.collection.objects.link(eyes)
    mat = bpy.data.materials.get("StudioEyeResin") or bpy.data.materials.new("StudioEyeResin")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.72, 0.73, 0.75, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.18
    eyes.data.materials.append(mat)
    _ensure_uv_layer(eyes)
    return eyes


def _remove_helper_geometry_and_groups(body: bpy.types.Object) -> None:
    remove_indices = set()
    for gname in ("HelperGeometry", "JointCubes"):
        vg = body.vertex_groups.get(gname)
        if vg is not None:
            remove_indices.add(vg.index)

    bm = bmesh.new()
    bm.from_mesh(body.data)
    deform = bm.verts.layers.deform.active
    to_del = []
    if deform is not None:
        for v in bm.verts:
            d = v[deform]
            if any(idx in d and d[idx] > 0.5 for idx in remove_indices):
                to_del.append(v)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="VERTS")
    bm.to_mesh(body.data)
    bm.free()
    body.data.update()

    # Remove non-deform helper/joint vertex groups so only real bone weights remain
    for vg in list(body.vertex_groups):
        if (
            vg.name.startswith("joint-")
            or vg.name.startswith("helper-")
            or vg.name in ("HelperGeometry", "JointCubes", "body")
        ):
            body.vertex_groups.remove(vg)


def create_mpfb_heroic_rigged_base(
    gender: float = 0.90,
    age: float = 0.46,
    muscle: float = 0.66,
    weight: float = 0.38,
    proportions: float = 0.55,
    head_scale: float = 1.03,
    hand_scale: float = 1.00,
    foot_scale: float = 1.00,
    target_height: float = STUDIO_HERO_HEIGHT_M,
    body_name: str = "Skin_HeadBody",
    rig_name: str = "StudioHumanoidRig",
    add_cape_bones: bool = True,
    add_socket_bones: bool = True,
) -> tuple[bpy.types.Object, bpy.types.Object, bpy.types.Object]:
    """Create a fresh CC0 MPFB2 human with native `game_engine` rig & artist-painted weights.

    Returns `(body_obj, eyes_obj, arm_obj)` normalized to exact unscaled `target_height` (1.52 m),
    feet at Z = 0.0, scale = (1, 1, 1).
    """
    body, eyes, arm_obj, _ = create_mpfb_heroic_rigged_base_with_assets(
        gender=gender,
        age=age,
        muscle=muscle,
        weight=weight,
        proportions=proportions,
        head_scale=head_scale,
        hand_scale=hand_scale,
        foot_scale=foot_scale,
        target_height=target_height,
        body_name=body_name,
        rig_name=rig_name,
        add_cape_bones=add_cape_bones,
        add_socket_bones=add_socket_bones,
        mhclo_specs=None,
    )
    return body, eyes, arm_obj


def create_mpfb_heroic_rigged_base_with_assets(
    gender: float = 0.90,
    age: float = 0.46,
    muscle: float = 0.66,
    weight: float = 0.38,
    proportions: float = 0.55,
    head_scale: float = 1.03,
    hand_scale: float = 1.00,
    foot_scale: float = 1.00,
    target_height: float = STUDIO_HERO_HEIGHT_M,
    body_name: str = "Skin_HeadBody",
    rig_name: str = "StudioHumanoidRig",
    add_cape_bones: bool = True,
    add_socket_bones: bool = True,
    mhclo_specs: list[tuple[str, str, str]] | None = None,
) -> tuple[bpy.types.Object, bpy.types.Object, bpy.types.Object, dict[str, bpy.types.Object]]:
    """Create a CC0 MPFB2 human with native `game_engine` rig, weights, and optional fitted `.mhclo` assets.

    `mhclo_specs`: list of `(output_obj_name, asset_type, rel_path)` relative to
      `assets/character_kit/mpfb_cc0_assets/extracted/`.
    """
    mpfb = import_mpfb()
    base = mpfb.__name__
    HumanService = importlib.import_module(f"{base}.services.humanservice").HumanService
    TargetService = importlib.import_module(f"{base}.services.targetservice").TargetService
    HumanObjectProperties = importlib.import_module(f"{base}.entities.objectproperties").HumanObjectProperties

    body = HumanService.create_human()
    body.name = body_name

    macro = TargetService.get_default_macro_info_dict()
    macro["gender"] = gender
    macro["age"] = age
    macro["muscle"] = muscle
    macro["weight"] = weight
    macro["proportions"] = proportions
    macro["cupsize"] = 0.25 if gender < 0.5 else 0.0
    macro["firmness"] = 0.65
    for k in ("gender", "age", "muscle", "weight", "proportions", "cupsize", "firmness"):
        HumanObjectProperties.set_value(k, float(macro[k]), entity_reference=body)
    TargetService.reapply_macro_details(body)
    TargetService.bake_targets(body)

    # Capture eye socket centers BEFORE deleting HelperGeometry
    eye_centers: dict[str, Vector] = {}
    for key, vgn in (("eye_left_pos", "helper-l-eye"), ("eye_right_pos", "helper-r-eye")):
        c = _vgroup_centroid(body, vgn)
        if c is not None:
            eye_centers[key] = c

    # Subtle realistic-heroic proportion morph BEFORE adding native rig so MPFB2 places joints accurately
    if abs(head_scale - 1.0) > 1e-4 or abs(hand_scale - 1.0) > 1e-4 or abs(foot_scale - 1.0) > 1e-4:
        neck = _vgroup_centroid(body, "joint-neck")
        l_hand = _vgroup_centroid(body, "joint-l-hand")
        r_hand = _vgroup_centroid(body, "joint-r-hand")
        l_ankle = _vgroup_centroid(body, "joint-l-ankle")
        r_ankle = _vgroup_centroid(body, "joint-r-ankle")

        def smooth01(x: float) -> float:
            x = max(0.0, min(1.0, x))
            return x * x * (3.0 - 2.0 * x)

        def morph_pt(p: Vector) -> Vector:
            p = p.copy()
            if neck is not None and p.z > neck.z - 0.03 and abs(head_scale - 1.0) > 1e-4:
                w = smooth01((p.z - (neck.z - 0.03)) / 0.085)
                p = neck + (p - neck) * (1.0 + (head_scale - 1.0) * w)
            if abs(hand_scale - 1.0) > 1e-4:
                for hc in (l_hand, r_hand):
                    if hc is not None:
                        d = (p - hc).length
                        if d < 0.14:
                            w = smooth01(1.0 - d / 0.14)
                            p = hc + (p - hc) * (1.0 + (hand_scale - 1.0) * w)
            if abs(foot_scale - 1.0) > 1e-4:
                for fc in (l_ankle, r_ankle):
                    if fc is not None and p.z < fc.z + 0.05:
                        d = (p - fc).length
                        if d < 0.22:
                            w = smooth01(1.0 - d / 0.22)
                            p = fc + (p - fc) * (1.0 + (foot_scale - 1.0) * w)
            return p

        for v in body.data.vertices:
            v.co = morph_pt(v.co)
        body.data.update()
        eye_centers = {k: morph_pt(pos) for k, pos in eye_centers.items()}

    # Add MPFB2's native `game_engine` skeleton & artist-painted weights BEFORE deleting helpers!
    arm_obj = HumanService.add_builtin_rig(body, "game_engine", import_weights=True)
    arm_obj.name = rig_name
    arm_obj.data.name = rig_name

    # Load & fit any requested official MakeHuman CC0 `.mhclo` assets BEFORE deleting helpers & scaling!
    loaded_assets: dict[str, bpy.types.Object] = {}
    if mhclo_specs:
        studio_kit_root = Path(__file__).resolve().parents[4]
        mh_extracted = studio_kit_root / "assets" / "character_kit" / "mpfb_cc0_assets" / "extracted"
        for out_name, asset_type, rel_path in mhclo_specs:
            abs_path = mh_extracted / rel_path
            if not abs_path.exists():
                raise FileNotFoundError(f"MPFB2 CC0 .mhclo asset not found: {abs_path}")
            asset_obj = HumanService.add_mhclo_asset(
                str(abs_path),
                body,
                asset_type=asset_type,
                subdiv_levels=0,
                material_type="NONE",
                set_up_rigging=True,
                interpolate_weights=True,
            )
            asset_obj.name = out_name
            loaded_assets[out_name] = asset_obj

    # Now clean helper geometry & unused non-bone vertex groups
    _remove_helper_geometry_and_groups(body)

    # Measure bare body bounds and center origin on pelvis XY so spine sits cleanly at (0, 0), feet at Z = 0
    bpy.context.view_layer.update()
    mins, maxs = _world_aabb([body])
    raw_h = max(0.05, maxs.z - mins.z)
    scale = target_height / raw_h

    # Detach temporarily to avoid double-transforming vertices
    arm_mw = arm_obj.matrix_world.copy()
    body_mw = body.matrix_world.copy()
    if "pelvis" in arm_obj.data.bones:
        pelvis_w = arm_mw @ arm_obj.data.bones["pelvis"].head_local
        origin = Vector((pelvis_w.x, pelvis_w.y, mins.z))
    else:
        origin = Vector(((mins.x + maxs.x) * 0.5, (mins.y + maxs.y) * 0.5, mins.z))
    body.parent = None
    body.matrix_world = Matrix.Identity(4)
    for v in body.data.vertices:
        v.co = ((body_mw @ v.co) - origin) * scale
    body.data.update()
    body.location = (0.0, 0.0, 0.0)
    body.rotation_euler = (0.0, 0.0, 0.0)
    body.scale = (1.0, 1.0, 1.0)

    for aobj in loaded_assets.values():
        a_mw = aobj.matrix_world.copy()
        aobj.parent = None
        aobj.matrix_world = Matrix.Identity(4)
        for v in aobj.data.vertices:
            v.co = ((a_mw @ v.co) - origin) * scale
        aobj.data.update()
        aobj.location = (0.0, 0.0, 0.0)
        aobj.rotation_euler = (0.0, 0.0, 0.0)
        aobj.scale = (1.0, 1.0, 1.0)

    scaled_eyes = {k: ((body_mw @ p) - origin) * scale for k, p in eye_centers.items()}
    eyes = _build_eyes(scaled_eyes, radius=0.0138)

    arm_obj.matrix_world = Matrix.Identity(4)
    arm_obj.location = (0.0, 0.0, 0.0)
    arm_obj.rotation_euler = (0.0, 0.0, 0.0)
    arm_obj.scale = (1.0, 1.0, 1.0)

    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_obj.data.edit_bones
    for b in eb:
        b.head = ((arm_mw @ b.head) - origin) * scale
        b.tail = ((arm_mw @ b.tail) - origin) * scale
    # Keep Root head strictly at origin
    if "Root" in eb:
        eb["Root"].head = Vector((0.0, 0.0, 0.0))
        eb["Root"].tail = Vector((0.0, 0.0, 0.14))

    # Rename core bones to canonical SkeletonProfileHumanoid names while preserving rolls & all 30 finger bones
    for old_name, new_name in MPFB_TO_CANONICAL_BONES.items():
        if old_name in eb:
            eb[old_name].name = new_name

    # Add 3x4 Cape Bone Grid anchored flush between the shoulder blades (hanging nearly vertically)
    if add_cape_bones and "UpperChest" in eb and "Shoulder.L" in eb and "Shoulder.R" in eb:
        sh_l = eb["UpperArm.L"].head.copy() if "UpperArm.L" in eb else Vector((0.15, 0.0, 1.24))
        sh_r = eb["UpperArm.R"].head.copy() if "UpperArm.R" in eb else Vector((-0.15, 0.0, 1.24))
        shld_z = (sh_l.z + sh_r.z) * 0.5 + 0.025
        back_pts = [
            v.co.y for v in body.data.vertices
            if abs(v.co.x) <= 0.14 and abs(v.co.z - shld_z) <= 0.05
        ]
        body_back_y = max(back_pts) if back_pts else max(sh_l.y, sh_r.y) + 0.06
        back_y_top = body_back_y + 0.018
        cape_cols = (("L", 0.098), ("C", 0.0), ("R", -0.098))
        row_zs = [shld_z - i * 0.215 for i in range(5)]
        row_ys = [back_y_top + i * 0.012 for i in range(5)]
        for col_name, cx in cape_cols:
            prev = "UpperChest"
            for ri in range(4):
                b = eb.new(f"Cape_{col_name}_{ri + 1:02d}")
                b.head = Vector((cx * (1.0 + ri * 0.11), row_ys[ri], row_zs[ri]))
                b.tail = Vector((cx * (1.0 + (ri + 1) * 0.11), row_ys[ri + 1], row_zs[ri + 1]))
                b.align_roll(Vector((0.0, -1.0, 0.0)))
                b.parent = eb[prev]
                b.use_connect = ri > 0
                b.use_deform = True
                prev = b.name

    # Add tail-anchored sockets (Blender parent_type="BONE" attaches child at bone TAIL!)
    if add_socket_bones and "Hips" in eb:
        pelvis_h = eb["Hips"].head.copy()
        waist_pts = [
            v.co for v in body.data.vertices
            if abs(v.co.z - (pelvis_h.z + 0.04)) <= 0.035 and abs(v.co.x) <= 0.22
        ]
        waist_rx = max((abs(p.x) for p in waist_pts), default=0.140)
        waist_cy = (sum(p.y for p in waist_pts) / len(waist_pts)) if waist_pts else pelvis_h.y

        for side, sfx in (("l", "L"), ("r", "R")):
            sx = 1.0 if side == "l" else -1.0
            hand_bn = f"Hand.{sfx}"
            mid_bn = f"middle_01_{side}"
            idx_bn = f"index_01_{side}"
            pnk_bn = f"pinky_01_{side}"
            if hand_bn in eb:
                p_wri = eb[hand_bn].head.copy()
                p_mid = eb[mid_bn].head.copy() if mid_bn in eb else eb[hand_bn].tail.copy()
                f_axis = p_mid - p_wri
                f_axis = f_axis.normalized() if f_axis.length > 1e-5 else Vector((0.0, -1.0, 0.0))

                if idx_bn in eb and pnk_bn in eb:
                    g_axis = eb[idx_bn].head - eb[pnk_bn].head
                    g_axis = g_axis.normalized() if g_axis.length > 1e-5 else Vector((0.0, -1.0, 0.0))
                else:
                    g_axis = Vector((0.0, -1.0, 0.0))

                palm_n = f_axis.cross(g_axis) if side == "l" else g_axis.cross(f_axis)
                palm_n = palm_n.normalized() if palm_n.length > 1e-5 else Vector((-sx, 0.0, 0.0))
                grip_center = p_wri + (p_mid - p_wri) * 0.85 + palm_n * 0.022

                ws = eb.new(f"WeaponSocket.{sfx}")
                # Tail sits inside the closed-fist palm pocket; bone +Y points pinky -> index/thumb (blade forward)
                ws.tail = grip_center
                ws.head = grip_center - g_axis * 0.040
                ws.align_roll(f_axis)
                ws.parent = eb[hand_bn]
                ws.use_connect = False
                ws.use_deform = False

            ss = eb.new(f"SheathSocket.{sfx}")
            # Tail sits at outer hip/belt; bone +Y points cleanly downward with a subtle ~12 deg backward cant
            belt_pos = Vector((sx * (waist_rx + 0.022), waist_cy + 0.012, pelvis_h.z + 0.035))
            ss.tail = belt_pos
            ss.head = belt_pos + Vector((0.0, -0.010, 0.048))
            ss.align_roll(Vector((sx, 0.0, 0.0)))
            ss.parent = eb["Hips"]
            ss.use_connect = False
            ss.use_deform = False

    bpy.ops.object.mode_set(mode="OBJECT")

    # Rename matching vertex groups on body (keep MPFB2's artist-painted weights intact!)
    for old_name, new_name in MPFB_TO_CANONICAL_BONES.items():
        vg = body.vertex_groups.get(old_name)
        if vg is not None:
            vg.name = new_name

    # Strip ANY vertex group that does not match a deform bone (e.g. MPFB2 "Left"/"Right" symmetry masks)
    # so they never steal slots during vertex_group_limit_total(limit=4)!
    valid_bone_names = {b.name for b in arm_obj.data.bones if b.use_deform}
    for vg in list(body.vertex_groups):
        if vg.name not in valid_bone_names:
            body.vertex_groups.remove(vg)

    # Re-parent body to arm_obj with existing Armature modifier
    body.parent = arm_obj
    amod = next((m for m in body.modifiers if m.type == "ARMATURE"), None)
    if amod is None:
        amod = body.modifiers.new("Armature", "ARMATURE")
    amod.object = arm_obj
    amod.use_deform_preserve_volume = False  # Match Godot 4.7 linear blend skinning

    # Clamp to <= 4 weights & normalize (ZERO ARMATURE_AUTO!)
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.vertex_group_limit_total(limit=4)
    bpy.ops.object.vertex_group_normalize_all(lock_active=False)

    # Guarantee zero unweighted verts
    unweighted = [v.index for v in body.data.vertices if not any(g.weight > 1e-4 for g in v.groups)]
    if unweighted:
        hips_vg = body.vertex_groups.get("Hips") or body.vertex_groups.new(name="Hips")
        hips_vg.add(unweighted, 1.0, "REPLACE")

    # Parent eyes to Head bone cleanly preserving exact world position
    eyes_mw = eyes.matrix_world.copy()
    eyes.parent = arm_obj
    eyes.parent_type = "BONE"
    eyes.parent_bone = "Head"
    bpy.context.view_layer.update()
    head_pb = arm_obj.pose.bones["Head"]
    bone_tail_world = arm_obj.matrix_world @ Matrix.Translation(head_pb.tail) @ head_pb.matrix.to_3x3().to_4x4()
    eyes.matrix_parent_inverse = bone_tail_world.inverted()
    eyes.matrix_world = eyes_mw

    # Apply studio grey resin & smooth shading
    resin = _make_grey_resin_mat()
    body.data.materials.clear()
    body.data.materials.append(resin)
    for p in body.data.polygons:
        p.use_smooth = True
    _ensure_uv_layer(body)

    # Finalize fitted .mhclo assets with canonical bone names, clean weights & Armature binding
    for aobj in loaded_assets.values():
        for old_name, new_name in MPFB_TO_CANONICAL_BONES.items():
            vg = aobj.vertex_groups.get(old_name)
            if vg is not None:
                vg.name = new_name
        for vg in list(aobj.vertex_groups):
            if vg.name not in valid_bone_names:
                aobj.vertex_groups.remove(vg)
        aobj.parent = arm_obj
        a_mod = next((m for m in aobj.modifiers if m.type == "ARMATURE"), None)
        if a_mod is None:
            a_mod = aobj.modifiers.new("Armature", "ARMATURE")
        a_mod.object = arm_obj
        a_mod.use_deform_preserve_volume = False
        bpy.ops.object.select_all(action="DESELECT")
        aobj.select_set(True)
        bpy.context.view_layer.objects.active = aobj
        bpy.ops.object.vertex_group_limit_total(limit=4)
        bpy.ops.object.vertex_group_normalize_all(lock_active=False)
        unw = [v.index for v in aobj.data.vertices if not any(g.weight > 1e-4 for g in v.groups)]
        if unw:
            hvg = aobj.vertex_groups.get("Hips") or aobj.vertex_groups.new(name="Hips")
            hvg.add(unw, 1.0, "REPLACE")
        for p in aobj.data.polygons:
            p.use_smooth = True
        _ensure_uv_layer(aobj)

    for pb in arm_obj.pose.bones:
        pb.rotation_mode = "QUATERNION"

    arm_obj["studio_rig_version"] = 3
    arm_obj["studio_rig_source"] = "mpfb2_game_engine"
    arm_obj["studio_target_height_m"] = float(target_height)
    body["studio_target_height_m"] = float(target_height)
    for k, pos in scaled_eyes.items():
        body[k] = [float(pos.x), float(pos.y), float(pos.z)]

    return body, eyes, arm_obj, loaded_assets
