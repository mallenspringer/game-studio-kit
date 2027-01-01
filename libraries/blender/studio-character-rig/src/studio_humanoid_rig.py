"""Canonical 39-bone Studio Humanoid Armature (SkeletonProfileHumanoid + 3x4 cape grid).

Designed for unscaled 1.0 Godot 4.7 Skeleton3D + SpringBoneSimulator3D export.
All animations should use `set_pose_world_euler(...)` to rotate bones cleanly in character
space (+X right-to-left pitch, +Y front-to-back roll/abduction, +Z up yaw twist).
"""

from __future__ import annotations

import math
from typing import Iterable

import bmesh
import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

STUDIO_HERO_HEIGHT_M = 1.52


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


def _vgroup_centroid(obj: bpy.types.Object, vg_name: str, fallback: tuple[float, float, float]) -> Vector:
    vg = obj.vertex_groups.get(vg_name)
    if vg is None:
        return Vector(fallback)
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
    return (acc / tw) if tw > 1e-6 else Vector(fallback)


def rescale_mesh_to_height(
    body_obj: bpy.types.Object,
    eyes_obj: bpy.types.Object | None = None,
    target_height: float = STUDIO_HERO_HEIGHT_M,
) -> float:
    """Normalize body (and optional eyes) to exact Godot world height, feet at Z=0, scale=(1,1,1)."""
    bpy.context.view_layer.update()
    mins, maxs = _world_aabb([body_obj])
    raw_h = max(0.05, maxs.z - mins.z)
    scale = target_height / raw_h
    origin = Vector(((mins.x + maxs.x) * 0.5, (mins.y + maxs.y) * 0.5, mins.z))

    targets = [body_obj] + ([eyes_obj] if eyes_obj is not None else [])
    for obj in targets:
        # Bake existing world transform into vertices, then apply uniform normalization
        mw = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = Matrix.Identity(4)
        for v in obj.data.vertices:
            wp = mw @ v.co
            v.co = (wp - origin) * scale
        obj.data.update()
        obj.scale = (1.0, 1.0, 1.0)
        obj.location = (0.0, 0.0, 0.0)
        obj.rotation_euler = (0.0, 0.0, 0.0)

    bpy.context.view_layer.update()
    return scale


def set_pose_world_quat(
    arm_obj: bpy.types.Object,
    bone_name: str,
    q_world: Quaternion,
) -> None:
    """Rotate a pose bone using a character-space quaternion delta stored in pose-local space."""
    pb = arm_obj.pose.bones.get(bone_name)
    if pb is None:
        return
    pb.rotation_mode = "QUATERNION"
    rest_q = pb.bone.matrix_local.to_quaternion()
    pb.rotation_quaternion = rest_q.inverted() @ q_world @ rest_q


def set_arm_pose_anatomical(
    arm_obj: bpy.types.Object,
    side: str,
    drop_deg: float = 36.0,
    swing_forward_deg: float = 0.0,
    elbow_flex_deg: float = 12.0,
    out_deg: float = 0.0,
    wrist_curl_deg: float = 0.0,
) -> None:
    """Pose UpperArm/LowerArm/Hand anatomically from A-pose with zero outward elbow splay.

    Applies adduction (`drop_deg - out_deg`) first, then pure sagittal forward/back swing
    around world +X (`swing_forward_deg > 0` swings forward toward -Y), and finally bends
    the elbow strictly in the post-parent sagittal plane (`elbow_flex_deg > 0` bends forearm
    forward/up toward -Y/+Z).
    """
    sfx = "L" if side.upper().startswith("L") else "R"
    sx = 1.0 if sfx == "L" else -1.0

    adduct = math.radians(drop_deg - out_deg)
    swing = math.radians(-swing_forward_deg)
    q_drop = Euler((0.0, sx * adduct, 0.0), "XYZ").to_quaternion()
    q_swing = Euler((swing, 0.0, 0.0), "XYZ").to_quaternion()
    q_upper = q_swing @ q_drop

    pb_u = arm_obj.pose.bones.get(f"UpperArm.{sfx}")
    if pb_u is not None:
        pb_u.rotation_mode = "QUATERNION"
        rest_u = pb_u.bone.matrix_local.to_quaternion()
        pb_u.rotation_quaternion = rest_u.inverted() @ q_upper @ rest_u

    pb_l = arm_obj.pose.bones.get(f"LowerArm.{sfx}")
    if pb_l is not None:
        pb_l.rotation_mode = "QUATERNION"
        rest_l = pb_l.bone.matrix_local.to_quaternion()
        q_hinge = Euler((math.radians(-elbow_flex_deg), 0.0, 0.0), "XYZ").to_quaternion()
        posed_l = q_upper @ rest_l
        pb_l.rotation_quaternion = posed_l.inverted() @ q_hinge @ posed_l

    if abs(wrist_curl_deg) > 1e-3:
        pb_h = arm_obj.pose.bones.get(f"Hand.{sfx}")
        if pb_h is not None:
            pb_h.rotation_mode = "QUATERNION"
            rest_h = pb_h.bone.matrix_local.to_quaternion()
            q_hand_parent = Euler((math.radians(-elbow_flex_deg), 0.0, 0.0), "XYZ").to_quaternion() @ q_upper
            q_curl = Euler((0.0, sx * math.radians(-wrist_curl_deg), 0.0), "XYZ").to_quaternion()
            posed_h = q_hand_parent @ rest_h
            pb_h.rotation_quaternion = posed_h.inverted() @ q_curl @ posed_h


def set_pose_world_euler(
    arm_obj: bpy.types.Object,
    bone_name: str,
    rx: float = 0.0,
    ry: float = 0.0,
    rz: float = 0.0,
) -> None:
    """Rotate a pose bone using character-space Euler deltas (XYZ radians) stored as quaternion.

    In Blender character space (character faces -Y, +Z up, +X left):
      rx > 0 pitches forward/up depending on limb pointing direction (world +X right-hand rule)
      ry rolls sideways around world +Y
      rz twists around world +Z
    """
    pb = arm_obj.pose.bones.get(bone_name)
    if pb is None:
        return
    pb.rotation_mode = "QUATERNION"
    rest_rot = pb.bone.matrix_local.to_3x3()
    delta_world = Euler((rx, ry, rz), "XYZ").to_matrix()
    local_mat = rest_rot.inverted() @ delta_world @ rest_rot
    pb.rotation_quaternion = local_mat.to_quaternion()


def build_studio_humanoid_armature(
    body_obj: bpy.types.Object,
    name: str = "StudioHumanoidRig",
) -> tuple[bpy.types.Object, dict[str, Vector]]:
    """Build the canonical 39-bone rig from MPFB2 joint-* centroids with deterministic bone rolls."""
    arm_data = bpy.data.armatures.new(name)
    arm_obj = bpy.data.objects.new(name, arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    pelvis = _vgroup_centroid(body_obj, "joint-pelvis", (0.0, 0.0, 0.79))
    sp1 = _vgroup_centroid(body_obj, "joint-spine-1", (0.0, 0.0, 0.88))
    sp2 = _vgroup_centroid(body_obj, "joint-spine-2", (0.0, 0.0, 0.99))
    sp3 = _vgroup_centroid(body_obj, "joint-spine-3", (0.0, 0.0, 1.11))
    sp4 = _vgroup_centroid(body_obj, "joint-spine-4", (0.0, 0.0, 1.22))
    neck = _vgroup_centroid(body_obj, "joint-neck", (0.0, 0.0, 1.28))
    head = _vgroup_centroid(body_obj, "joint-head", (0.0, 0.0, 1.36))
    _, bmax = _world_aabb([body_obj])
    head_top = Vector((head.x, head.y, bmax.z))

    def add_bone(
        bname: str,
        h: Vector,
        t: Vector,
        parent_name: str | None = None,
        connect: bool = False,
        roll_axis: Vector = Vector((0.0, -1.0, 0.0)),
    ) -> bpy.types.EditBone:
        b = eb.new(bname)
        b.head = h
        if (t - h).length < 0.005:
            t = h + Vector((0.0, 0.0, 0.04))
        b.tail = t
        b.align_roll(roll_axis)
        if parent_name and parent_name in eb:
            b.parent = eb[parent_name]
            b.use_connect = connect
        return b

    add_bone("Root", Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 0.14)), None, False)
    add_bone("Hips", pelvis, sp1, "Root", False)
    add_bone("Spine", sp1, sp2, "Hips", True)
    add_bone("Chest", sp2, sp3, "Spine", True)
    add_bone("UpperChest", sp3, sp4, "Chest", True)
    add_bone("Neck", neck, head, "UpperChest", False)
    add_bone("Head", head, head_top, "Neck", True)

    landmarks: dict[str, Vector] = {
        "pelvis": pelvis.copy(),
        "upper_chest": sp3.copy(),
        "neck": neck.copy(),
        "head": head.copy(),
    }

    for side, sfx in (("l", "L"), ("r", "R")):
        sx = 1.0 if side == "l" else -1.0
        clav = _vgroup_centroid(body_obj, f"joint-{side}-clavicle", (sx * 0.045, 0.0, 1.24))
        shld = _vgroup_centroid(body_obj, f"joint-{side}-shoulder", (sx * 0.155, 0.0, 1.23))
        elbw = _vgroup_centroid(body_obj, f"joint-{side}-elbow", (sx * 0.31, 0.0, 1.06))
        hand = _vgroup_centroid(body_obj, f"joint-{side}-hand", (sx * 0.45, 0.0, 0.91))
        hand_dir = (hand - elbw).normalized()
        palm = hand + hand_dir * 0.032
        hand_tip = hand + hand_dir * 0.085

        add_bone(f"Shoulder.{sfx}", clav, shld, "UpperChest", False, Vector((0.0, 0.0, 1.0)))
        add_bone(f"UpperArm.{sfx}", shld, elbw, f"Shoulder.{sfx}", True, Vector((0.0, 0.0, 1.0)))
        add_bone(f"LowerArm.{sfx}", elbw, hand, f"UpperArm.{sfx}", True, Vector((0.0, 0.0, 1.0)))
        add_bone(f"Hand.{sfx}", hand, hand_tip, f"LowerArm.{sfx}", True, Vector((0.0, 0.0, 1.0)))
        add_bone(
            f"WeaponSocket.{sfx}",
            palm,
            palm + Vector((0.0, -0.055, 0.0)),
            f"Hand.{sfx}",
            False,
            Vector((0.0, 0.0, 1.0)),
        )
        add_bone(
            f"SheathSocket.{sfx}",
            pelvis + Vector((sx * 0.175, 0.015, -0.05)),
            pelvis + Vector((sx * 0.195, 0.075, -0.26)),
            "Hips",
            False,
            Vector((0.0, 0.0, 1.0)),
        )

        hip_j = _vgroup_centroid(body_obj, f"joint-{side}-upper-leg", (sx * 0.085, 0.0, 0.78))
        knee_j = _vgroup_centroid(body_obj, f"joint-{side}-knee", (sx * 0.088, -0.01, 0.42))
        ankle_j = _vgroup_centroid(body_obj, f"joint-{side}-ankle", (sx * 0.088, 0.02, 0.068))
        ball_j = _vgroup_centroid(body_obj, f"joint-{side}-foot-1", (sx * 0.088, -0.092, 0.022))
        toe_j = _vgroup_centroid(body_obj, f"joint-{side}-foot-2", (sx * 0.088, -0.155, 0.014))
        ball_j.z = 0.022
        toe_j.z = 0.014

        add_bone(f"UpperLeg.{sfx}", hip_j, knee_j, "Hips", False, Vector((0.0, -1.0, 0.0)))
        add_bone(f"LowerLeg.{sfx}", knee_j, ankle_j, f"UpperLeg.{sfx}", True, Vector((0.0, -1.0, 0.0)))
        add_bone(f"Foot.{sfx}", ankle_j, ball_j, f"LowerLeg.{sfx}", True, Vector((0.0, 0.0, 1.0)))
        add_bone(f"Toes.{sfx}", ball_j, toe_j, f"Foot.{sfx}", True, Vector((0.0, 0.0, 1.0)))

        landmarks[f"shld_{sfx}"] = shld.copy()
        landmarks[f"elbw_{sfx}"] = elbw.copy()
        landmarks[f"hip_{sfx}"] = hip_j.copy()
        landmarks[f"knee_{sfx}"] = knee_j.copy()
        landmarks[f"ankle_{sfx}"] = ankle_j.copy()

    # 3x4 Cape Bone Grid (Left, Center, Right) draped cleanly behind shoulders/scapulae
    shld_z = (landmarks["shld_L"].z + landmarks["shld_R"].z) * 0.5 + 0.035
    back_y_top = max(landmarks["shld_L"].y, landmarks["shld_R"].y) + 0.145
    cape_cols = (("L", 0.13), ("C", 0.0), ("R", -0.13))
    row_zs = [shld_z - i * 0.22 for i in range(5)]
    row_ys = [back_y_top + i * 0.048 for i in range(5)]
    for col_name, cx in cape_cols:
        prev = "UpperChest"
        for ri in range(4):
            h = Vector((cx * (1.0 + ri * 0.11), row_ys[ri], row_zs[ri]))
            t = Vector((cx * (1.0 + (ri + 1) * 0.11), row_ys[ri + 1], row_zs[ri + 1]))
            bname = f"Cape_{col_name}_{ri + 1:02d}"
            add_bone(bname, h, t, prev, connect=(ri > 0), roll_axis=Vector((0.0, -1.0, 0.0)))
            prev = bname

    bpy.ops.object.mode_set(mode="OBJECT")
    arm_obj.scale = (1.0, 1.0, 1.0)
    for pb in arm_obj.pose.bones:
        pb.rotation_mode = "QUATERNION"
    return arm_obj, landmarks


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


def build_and_skin_cape(
    arm_obj: bpy.types.Object,
    body_obj: bpy.types.Object,
    landmarks: dict[str, Vector],
    min_clearance_m: float = 0.042,
    material: bpy.types.Material | None = None,
    tunic_obj: bpy.types.Object | None = None,
) -> bpy.types.Object:
    """Create a 12x12 quad draped cape anchored flush to the upper back, skinned to 3x4 cape bones."""
    surface_obj = tunic_obj if tunic_obj is not None else body_obj
    surface_inv = surface_obj.matrix_world.inverted()
    surface_mw = surface_obj.matrix_world
    shld_z = (landmarks["shld_L"].z + landmarks["shld_R"].z) * 0.5 + 0.025
    cols = 12
    rows = 12
    half_w_top = 0.104
    half_w_bot = 0.245
    length = 0.88
    max_clr = max(0.032, min(min_clearance_m, 0.036))

    # Measure upper-back Y across the shoulder blades so row 0 hugs the back cleanly between the arms
    top_y_by_col: list[float] = []
    for c in range(cols + 1):
        u = (c / cols) * 2.0 - 1.0
        x = u * half_w_top
        hit, loc, _nrm, _ = surface_obj.closest_point_on_mesh(surface_inv @ Vector((x, 0.45, shld_z)))
        if hit:
            wloc = surface_mw @ loc
            top_y_by_col.append(float(wloc.y) + 0.017)
        else:
            top_y_by_col.append(max(landmarks["shld_L"].y, landmarks["shld_R"].y) + 0.089)

    back_y_anchor = max(top_y_by_col) if top_y_by_col else 0.11
    body_inv = body_obj.matrix_world.inverted()
    body_mw = body_obj.matrix_world

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    grid_verts = []
    for r in range(rows + 1):
        v = r / rows
        row_list = []
        # Delayed flare keeps upper cape strictly between deltoids/arms down past elbows
        hw = half_w_top + (half_w_bot - half_w_top) * (v ** 1.65)
        z = shld_z - v * length
        clr = 0.022 + (max_clr - 0.022) * min(1.0, v / 0.25)
        for c in range(cols + 1):
            u = (c / cols) * 2.0 - 1.0  # -1..+1
            x = u * hw
            pleat = math.sin(u * math.pi * 3.0) * (0.0035 + 0.014 * v)
            # Gentle rearward wrap on outer shoulder edges so cape clears upper arms cleanly
            curve_wrap = (u * u) * 0.010 * (1.0 - 0.6 * v)
            y_top = top_y_by_col[c]
            base_y = y_top * (1.0 - v) + (back_y_anchor + 0.048) * v + math.sin(v * math.pi) * 0.010
            pt = Vector((x, base_y + pleat + curve_wrap, z))

            # Guarantee outward clearance from torso back without snapping to wide sleeves
            for tgt_obj, tgt_inv, tgt_mw in (
                (surface_obj, surface_inv, surface_mw),
                (body_obj, body_inv, body_mw),
            ):
                hit, loc, _nrm, _ = tgt_obj.closest_point_on_mesh(tgt_inv @ Vector((max(-0.15, min(0.15, x)), pt.y, z)))
                if hit:
                    wloc = tgt_mw @ loc
                    if abs(wloc.x) <= 0.17 and pt.y < wloc.y + clr:
                        pt.y = wloc.y + clr
            row_list.append(bm.verts.new(pt))
        grid_verts.append(row_list)

    for r in range(rows):
        for c in range(cols):
            f = bm.faces.new((
                grid_verts[r][c],
                grid_verts[r][c + 1],
                grid_verts[r + 1][c + 1],
                grid_verts[r + 1][c],
            ))
            uvs = (
                (c / cols, 1.0 - r / rows),
                ((c + 1) / cols, 1.0 - r / rows),
                ((c + 1) / cols, 1.0 - (r + 1) / rows),
                (c / cols, 1.0 - (r + 1) / rows),
            )
            for loop, uv in zip(f.loops, uvs):
                loop[uv_layer].uv = uv

    mesh = bpy.data.meshes.new("HeroCapeMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True

    cape = bpy.data.objects.new("HeroCape", mesh)
    bpy.context.scene.collection.objects.link(cape)

    if material is None:
        material = bpy.data.materials.get("StudioCapeResin") or bpy.data.materials.new("StudioCapeResin")
        material.use_nodes = True
        bsdf = material.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (0.24, 0.28, 0.34, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.58
    cape.data.materials.append(material)

    col_names = ("L", "C", "R")
    vgs = {}
    for cn in col_names:
        for ri in range(1, 5):
            bn = f"Cape_{cn}_{ri:02d}"
            vgs[bn] = cape.vertex_groups.new(name=bn)
    vg_chest = cape.vertex_groups.new(name="UpperChest")

    for r in range(rows + 1):
        v = r / rows
        row_pos = v * 3.0
        r0 = min(3, int(row_pos))
        r1 = min(3, r0 + 1)
        rf = row_pos - r0
        for c in range(cols + 1):
            vi = r * (cols + 1) + c
            if r == 0:
                # Collar stays 100% pinned to UpperChest under Godot SpringBoneSimulator3D
                vg_chest.add([vi], 1.0, "REPLACE")
                continue

            u = c / cols  # 0 (R/-X) .. 1 (L/+X)
            col_pos = (1.0 - u) * 2.0  # 0=L, 1=C, 2=R
            c0 = min(2, int(col_pos))
            c1 = min(2, c0 + 1)
            cf = col_pos - c0

            if r == 1:
                vg_chest.add([vi], 0.35, "REPLACE")
                rem = 0.65
                raw = [
                    (f"Cape_{col_names[c0]}_01", (1.0 - cf) * rem),
                    (f"Cape_{col_names[c1]}_01", cf * rem),
                ]
            else:
                rem = 1.0
                raw = [
                    (f"Cape_{col_names[c0]}_{r0 + 1:02d}", (1.0 - cf) * (1.0 - rf) * rem),
                    (f"Cape_{col_names[c1]}_{r0 + 1:02d}", cf * (1.0 - rf) * rem),
                    (f"Cape_{col_names[c0]}_{r1 + 1:02d}", (1.0 - cf) * rf * rem),
                    (f"Cape_{col_names[c1]}_{r1 + 1:02d}", cf * rf * rem),
                ]
            merged: dict[str, float] = {}
            for bn, w in raw:
                if w > 1e-4:
                    merged[bn] = merged.get(bn, 0.0) + w
            limit_k = 3 if r == 1 else 4
            top = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)[:limit_k]
            s = sum(w for _, w in top)
            if s > 0:
                for bn, w in top:
                    vgs[bn].add([vi], (w / s) * rem, "REPLACE")

    cape.parent = arm_obj
    mod = cape.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    return cape


def skin_body_and_eyes(
    body_obj: bpy.types.Object,
    eyes_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object,
    max_influences: int = 4,
) -> None:
    """Automatic heat-weight skinning excluding cape/sockets, clamped to <= 4 weights, normalized."""
    for b in arm_obj.data.bones:
        if b.name.startswith("Cape_") or "Socket" in b.name:
            b.use_deform = False

    body_obj.vertex_groups.clear()
    bpy.ops.object.select_all(action="DESELECT")
    body_obj.select_set(True)
    arm_obj.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")

    for b in arm_obj.data.bones:
        if b.name.startswith("Cape_"):
            b.use_deform = True

    bpy.ops.object.select_all(action="DESELECT")
    body_obj.select_set(True)
    bpy.context.view_layer.objects.active = body_obj
    bpy.ops.object.vertex_group_limit_total(limit=max_influences)
    bpy.ops.object.vertex_group_normalize_all(lock_active=False)

    # Guarantee zero unweighted vertices
    unweighted = [v.index for v in body_obj.data.vertices if not any(g.weight > 1e-4 for g in v.groups)]
    if unweighted:
        hips_vg = body_obj.vertex_groups.get("Hips") or body_obj.vertex_groups.new(name="Hips")
        hips_vg.add(unweighted, 1.0, "REPLACE")

    _ensure_uv_layer(body_obj)

    if eyes_obj is not None:
        _ensure_uv_layer(eyes_obj)
        eyes_mw = eyes_obj.matrix_world.copy()
        eyes_obj.parent = arm_obj
        eyes_obj.parent_type = "BONE"
        eyes_obj.parent_bone = "Head"
        bpy.context.view_layer.update()
        # Preserve exact world-space eye socket position relative to Head bone tail
        head_pb = arm_obj.pose.bones["Head"]
        bone_tail_world = arm_obj.matrix_world @ Matrix.Translation(head_pb.tail) @ head_pb.matrix.to_3x3().to_4x4()
        eyes_obj.matrix_parent_inverse = bone_tail_world.inverted()
        eyes_obj.matrix_world = eyes_mw
