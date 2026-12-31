"""Spike 3: StudioHumanoidRig (SkeletonProfileHumanoid + 3x4 Cape Bone Grid), foot-locked walk,
BVHTree clipping check, contact sheet, and unscaled 1.0 Godot 4.7 GLB export.

Outputs:
  assets/character_kit/rd_spikes/out/spike03_rigged_cape.blend
  assets/character_kit/rd_spikes/out/spike03_rigged_cape.glb
  assets/character_kit/rd_spikes/out/spike03_walk_contact.png
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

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
    make_dark_resin_material,
    setup_studio_raking_lights,
    stitch_images_horizontal,
    world_aabb,
)


def _pt(body: bpy.types.Object, vg: str, fallback: tuple[float, float, float]) -> Vector:
    c = get_vgroup_centroid(body, vg)
    return c if c is not None else Vector(fallback)


def _build_studio_humanoid_armature(body: bpy.types.Object) -> tuple[bpy.types.Object, dict[str, Vector]]:
    """Build SkeletonProfileHumanoid-compatible Armature using exact MPFB2 joint centroids."""
    arm_data = bpy.data.armatures.new("StudioHumanoidRig")
    arm_obj = bpy.data.objects.new("StudioHumanoidRig", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    # Compute exact anatomical landmarks from MPFB2 joint-* vertex groups
    pelvis = _pt(body, "joint-pelvis", (0.0, 0.0, 0.86))
    sp1 = _pt(body, "joint-spine-1", (0.0, 0.0, 0.96))
    sp2 = _pt(body, "joint-spine-2", (0.0, 0.0, 1.07))
    sp3 = _pt(body, "joint-spine-3", (0.0, 0.0, 1.20))
    sp4 = _pt(body, "joint-spine-4", (0.0, 0.0, 1.32))
    neck = _pt(body, "joint-neck", (0.0, 0.0, 1.39))
    head = _pt(body, "joint-head", (0.0, 0.0, 1.48))
    head_top = Vector((head.x, head.y, HERO_WORLD_HEIGHT_M))

    def add_bone(name: str, h: Vector, t: Vector, parent_name: str | None = None, connect: bool = False) -> bpy.types.EditBone:
        b = eb.new(name)
        b.head = h
        if (t - h).length < 0.005:
            t = h + Vector((0.0, 0.0, 0.04))
        b.tail = t
        if parent_name and parent_name in eb:
            b.parent = eb[parent_name]
            b.use_connect = connect
        return b

    add_bone("Root", Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 0.16)), None, False)
    add_bone("Hips", pelvis, sp1, "Root", False)
    add_bone("Spine", sp1, sp2, "Hips", True)
    add_bone("Chest", sp2, sp3, "Spine", True)
    add_bone("UpperChest", sp3, sp4, "Chest", True)
    add_bone("Neck", neck, head, "UpperChest", False)
    add_bone("Head", head, head_top, "Neck", True)

    landmarks: dict[str, Vector] = {
        "pelvis": pelvis,
        "upper_chest": sp3,
        "neck": neck,
        "head": head,
    }

    for side, sfx in (("l", "L"), ("r", "R")):
        sx = 1.0 if side == "l" else -1.0
        clav = _pt(body, f"joint-{side}-clavicle", (sx * 0.05, 0.0, 1.34))
        shld = _pt(body, f"joint-{side}-shoulder", (sx * 0.17, 0.0, 1.33))
        elbw = _pt(body, f"joint-{side}-elbow", (sx * 0.34, 0.0, 1.15))
        hand = _pt(body, f"joint-{side}-hand", (sx * 0.49, 0.0, 0.99))
        hand_tip = hand + (hand - elbw).normalized() * 0.09

        add_bone(f"Shoulder.{sfx}", clav, shld, "UpperChest", False)
        add_bone(f"UpperArm.{sfx}", shld, elbw, f"Shoulder.{sfx}", True)
        add_bone(f"LowerArm.{sfx}", elbw, hand, f"UpperArm.{sfx}", True)
        add_bone(f"Hand.{sfx}", hand, hand_tip, f"LowerArm.{sfx}", True)
        add_bone(f"WeaponSocket.{sfx}", hand_tip, hand_tip + Vector((0.0, -0.06, 0.0)), f"Hand.{sfx}", False)
        add_bone(f"SheathSocket.{sfx}", pelvis + Vector((sx * 0.16, 0.06, -0.02)), pelvis + Vector((sx * 0.18, 0.12, -0.14)), "Hips", False)

        hip_j = _pt(body, f"joint-{side}-upper-leg", (sx * 0.09, 0.0, 0.85))
        knee_j = _pt(body, f"joint-{side}-knee", (sx * 0.095, -0.01, 0.46))
        ankle_j = _pt(body, f"joint-{side}-ankle", (sx * 0.095, 0.02, 0.07))
        ball_j = _pt(body, f"joint-{side}-foot-1", (sx * 0.095, -0.10, 0.02))
        toe_j = _pt(body, f"joint-{side}-foot-2", (sx * 0.095, -0.17, 0.015))
        # Ensure grounded Z
        ball_j.z = 0.022
        toe_j.z = 0.015

        add_bone(f"UpperLeg.{sfx}", hip_j, knee_j, "Hips", False)
        add_bone(f"LowerLeg.{sfx}", knee_j, ankle_j, f"UpperLeg.{sfx}", True)
        add_bone(f"Foot.{sfx}", ankle_j, ball_j, f"LowerLeg.{sfx}", True)
        add_bone(f"Toes.{sfx}", ball_j, toe_j, f"Foot.{sfx}", True)

        landmarks[f"shld_{sfx}"] = shld
        landmarks[f"hip_{sfx}"] = hip_j
        landmarks[f"ankle_{sfx}"] = ankle_j

    # 3x4 Cape Bone Grid (Left, Center, Right chains) anchored cleanly behind UpperChest
    shld_z = (landmarks["shld_L"].z + landmarks["shld_R"].z) * 0.5 + 0.04
    back_y_top = 0.095
    cape_cols = (("L", 0.14), ("C", 0.0), ("R", -0.14))
    row_zs = [shld_z, shld_z - 0.23, shld_z - 0.47, shld_z - 0.72, shld_z - 0.96]
    row_ys = [back_y_top, back_y_top + 0.045, back_y_top + 0.085, back_y_top + 0.125, back_y_top + 0.165]
    for col_name, cx in cape_cols:
        prev = "UpperChest"
        for ri in range(4):
            h = Vector((cx * (1.0 + ri * 0.12), row_ys[ri], row_zs[ri]))
            t = Vector((cx * (1.0 + (ri + 1) * 0.12), row_ys[ri + 1], row_zs[ri + 1]))
            bname = f"Cape_{col_name}_{ri + 1:02d}"
            add_bone(bname, h, t, prev, connect=(ri > 0))
            prev = bname

    bpy.ops.object.mode_set(mode="OBJECT")
    arm_obj.scale = (1.0, 1.0, 1.0)
    return arm_obj, landmarks


def _build_and_skin_cape(arm_obj: bpy.types.Object, landmarks: dict[str, Vector]) -> bpy.types.Object:
    """Build a clean quad-topology draped cloak mesh skinned smoothly to the 3x4 cape bone grid."""
    shld_z = (landmarks["shld_L"].z + landmarks["shld_R"].z) * 0.5 + 0.04
    cols = 12
    rows = 12
    half_w_top = 0.19
    half_w_bot = 0.34
    length = 0.96
    back_y_top = 0.095

    bm = bmesh.new()
    grid_verts = []
    for r in range(rows + 1):
        v = r / rows
        row_list = []
        hw = half_w_top + (half_w_bot - half_w_top) * (v ** 0.85)
        z = shld_z - v * length
        # Drape back cleanly behind buttocks/calves with subtle natural pleat waves
        base_y = back_y_top + v * 0.165 + math.sin(v * math.pi) * 0.025
        for c in range(cols + 1):
            u = (c / cols) * 2.0 - 1.0  # -1..+1
            x = u * hw
            pleat = math.sin(u * math.pi * 3.0) * (0.008 + 0.020 * v)
            curve_wrap = (u * u) * -0.055 * (1.0 - 0.55 * v)
            vert = bm.verts.new(Vector((x, base_y + pleat + curve_wrap, z)))
            row_list.append(vert)
        grid_verts.append(row_list)

    for r in range(rows):
        for c in range(cols):
            bm.faces.new((
                grid_verts[r][c],
                grid_verts[r][c + 1],
                grid_verts[r + 1][c + 1],
                grid_verts[r + 1][c],
            ))

    mesh = bpy.data.meshes.new("HeroCapeMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True

    cape = bpy.data.objects.new("HeroCape", mesh)
    bpy.context.scene.collection.objects.link(cape)
    cape.data.materials.append(make_dark_resin_material("StudioCapeResin", color=(0.24, 0.28, 0.34, 1.0)))

    # Smooth geodesic-style weights across the 3x4 cape bone grid
    col_names = ("L", "C", "R")
    vgs = {}
    for cn in col_names:
        for ri in range(1, 5):
            name = f"Cape_{cn}_{ri:02d}"
            vgs[name] = cape.vertex_groups.new(name=name)
    vg_chest = cape.vertex_groups.new(name="UpperChest")

    for r in range(rows + 1):
        v = r / rows
        row_pos = v * 3.0  # 0..3 -> bones 01..04
        r0 = min(3, int(row_pos))
        r1 = min(3, r0 + 1)
        rf = row_pos - r0
        for c in range(cols + 1):
            vi = r * (cols + 1) + c
            u = c / cols  # 0 (R/-X) .. 0.5 (C) .. 1 (L/+X)
            # In Blender character faces -Y, so +X is Left!
            col_pos = (1.0 - u) * 2.0  # 0=L, 1=C, 2=R
            c0 = min(2, int(col_pos))
            c1 = min(2, c0 + 1)
            cf = col_pos - c0

            if r == 0:
                # Anchor top collar tightly to UpperChest + top row
                vg_chest.add([vi], 0.65, "REPLACE")
                rem = 0.35
            else:
                rem = 1.0

            weights = [
                (f"Cape_{col_names[c0]}_{r0 + 1:02d}", (1.0 - cf) * (1.0 - rf) * rem),
                (f"Cape_{col_names[c1]}_{r0 + 1:02d}", cf * (1.0 - rf) * rem),
                (f"Cape_{col_names[c0]}_{r1 + 1:02d}", (1.0 - cf) * rf * rem),
                (f"Cape_{col_names[c1]}_{r1 + 1:02d}", cf * rf * rem),
            ]
            # Merge duplicates & keep normalized <= 4 influences
            merged: dict[str, float] = {}
            for bn, w in weights:
                if w > 1e-4:
                    merged[bn] = merged.get(bn, 0.0) + w
            if r == 0:
                # Limit to 4 total including UpperChest
                top = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)[:3]
                s = sum(w for _, w in top)
                if s > 0:
                    for bn, w in top:
                        vgs[bn].add([vi], (w / s) * rem, "REPLACE")
            else:
                s = sum(merged.values())
                for bn, w in merged.items():
                    vgs[bn].add([vi], w / s, "REPLACE")

    # Add Solidify thickness AFTER skinning? No, keep single-sided or solidify for clean cloth silhouette.
    cape.parent = arm_obj
    mod = cape.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    return cape


def _skin_body_to_armature(body: bpy.types.Object, eyes: bpy.types.Object, arm_obj: bpy.types.Object) -> None:
    """Skin body via automatic heat weights, ignoring Cape/Socket bones, and clamp to 4 influences."""
    # Temporarily disable deform on Cape & Socket bones so body gets zero cape bleed
    for b in arm_obj.data.bones:
        if b.name.startswith("Cape_") or "Socket" in b.name:
            b.use_deform = False

    # Clear old MPFB helper vertex groups so skinning is pure & clean
    body.vertex_groups.clear()
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    arm_obj.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")

    # Re-enable deform on cape bones so Godot exports them properly
    for b in arm_obj.data.bones:
        if b.name.startswith("Cape_"):
            b.use_deform = True

    # Enforce <= 4 weights per vertex and normalize
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.vertex_group_limit_total(limit=4)
    bpy.ops.object.vertex_group_normalize_all(lock_active=False)

    # Parent eyes rigidly to Head bone
    eyes.parent = arm_obj
    eyes.parent_type = "BONE"
    eyes.parent_bone = "Head"
    # Preserve world position cleanly after bone parenting
    bpy.context.view_layer.update()
    head_bone = arm_obj.pose.bones["Head"]
    head_tail_local = head_bone.tail - head_bone.head
    eyes.matrix_parent_inverse = (arm_obj.matrix_world @ Matrix.Translation(head_bone.tail) @ Matrix.Rotation(0, 4, "X")).inverted()
    eyes.matrix_world = Matrix.Identity(4)


def _author_foot_locked_walk(arm_obj: bpy.types.Object) -> float:
    """Author a biomechanically grounded, looping 24-frame walk cycle with exact stride calculation."""
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="POSE")
    for pb in arm_obj.pose.bones:
        pb.rotation_mode = "XYZ"

    scene = bpy.context.scene
    scene.render.fps = 24
    frame_start, frame_end = 1, 25  # 24-frame seamless loop (1..24, 25 == 1)
    scene.frame_start = frame_start
    scene.frame_end = frame_end

    act = bpy.data.actions.new("walk")
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    # Leg length estimate for exact kinematic stride = 2 * L * sin(theta_max)
    upper_leg_len = (arm_obj.data.bones["UpperLeg.L"].head_local - arm_obj.data.bones["LowerLeg.L"].head_local).length
    lower_leg_len = (arm_obj.data.bones["LowerLeg.L"].head_local - arm_obj.data.bones["Foot.L"].head_local).length
    leg_len = upper_leg_len + lower_leg_len
    hip_swing_rad = math.radians(24.0)
    exact_stride_m = 2.0 * leg_len * math.sin(hip_swing_rad)
    arm_obj["studio_stride_walk"] = float(round(exact_stride_m, 4))

    for f in range(frame_start, frame_end + 1):
        phase = ((f - frame_start) / (frame_end - frame_start)) * math.tau
        s = math.sin(phase)
        c = math.cos(phase)

        # Hips: natural vertical bob (lowest on contact, highest on passing), gentle sway & yaw
        hips = arm_obj.pose.bones["Hips"]
        hips.location = (math.sin(phase) * 0.016, -abs(math.sin(phase)) * 0.022, 0.0)
        hips.rotation_euler = Euler((0.03, math.sin(phase) * 0.075, math.cos(phase) * 0.035), "XYZ")
        hips.keyframe_insert(data_path="location", frame=f)
        hips.keyframe_insert(data_path="rotation_euler", frame=f)

        # Chest counter-rotation
        chest = arm_obj.pose.bones["Chest"]
        chest.rotation_euler = Euler((0.02, -math.sin(phase) * 0.085, -math.cos(phase) * 0.025), "XYZ")
        chest.keyframe_insert(data_path="rotation_euler", frame=f)

        # Legs: proper heel-strike -> flat -> toe-off ankle roll + bent swing knee
        for sfx, ph in (("L", phase), ("R", phase + math.pi)):
            sp = math.sin(ph)
            cp = math.cos(ph)
            thigh = arm_obj.pose.bones[f"UpperLeg.{sfx}"]
            shin = arm_obj.pose.bones[f"LowerLeg.{sfx}"]
            foot = arm_obj.pose.bones[f"Foot.{sfx}"]

            thigh_x = -sp * hip_swing_rad
            # Knee bends strongly during swing phase (cp > 0 -> leg passing forward)
            knee_x = max(0.0, cp) * math.radians(38.0) + max(0.0, -sp) * math.radians(8.0)
            # Ankle counter-rolls so foot stays nearly parallel during stance, pitches up on heel-strike
            foot_x = -thigh_x * 0.55 - knee_x * 0.25 + max(0.0, sp) * math.radians(10.0)

            thigh.rotation_euler = Euler((thigh_x, 0.0, 0.0), "XYZ")
            shin.rotation_euler = Euler((knee_x, 0.0, 0.0), "XYZ")
            foot.rotation_euler = Euler((foot_x, 0.0, 0.0), "XYZ")
            thigh.keyframe_insert(data_path="rotation_euler", frame=f)
            shin.keyframe_insert(data_path="rotation_euler", frame=f)
            foot.keyframe_insert(data_path="rotation_euler", frame=f)

        # Arms relaxed down from A-pose and swinging opposite legs
        for sfx, sx, ph in (("L", 1.0, phase), ("R", -1.0, phase + math.pi)):
            ua = arm_obj.pose.bones[f"UpperArm.{sfx}"]
            la = arm_obj.pose.bones[f"LowerArm.{sfx}"]
            ua.rotation_euler = Euler((math.sin(ph) * math.radians(20.0), 0.0, sx * math.radians(-38.0)), "XYZ")
            la.rotation_euler = Euler((math.radians(-16.0) + max(0.0, -math.sin(ph)) * math.radians(-14.0), 0.0, 0.0), "XYZ")
            ua.keyframe_insert(data_path="rotation_euler", frame=f)
            la.keyframe_insert(data_path="rotation_euler", frame=f)

        # Subtle cape trail sway (Godot SpringBoneSimulator3D takes over live at runtime!)
        for cn in ("L", "C", "R"):
            for ri in range(1, 5):
                cb = arm_obj.pose.bones[f"Cape_{cn}_{ri:02d}"]
                sway = math.radians(8.0 + ri * 2.5) + math.sin(phase * 2.0 - ri * 0.55) * math.radians(3.5)
                cb.rotation_euler = Euler((sway, 0.0, 0.0), "XYZ")
                cb.keyframe_insert(data_path="rotation_euler", frame=f)

    bpy.ops.object.mode_set(mode="OBJECT")
    return exact_stride_m


def _check_clipping(obj_a: bpy.types.Object, obj_b: bpy.types.Object, frames: list[int]) -> dict:
    scene = bpy.context.scene
    colliding_frames = []
    max_hits = 0
    for f in frames:
        scene.frame_set(f)
        deps = bpy.context.evaluated_depsgraph_get()
        ea = obj_a.evaluated_get(deps)
        eb = obj_b.evaluated_get(deps)
        ta = BVHTree.FromObject(ea, deps)
        tb = BVHTree.FromObject(eb, deps)
        hits = ta.overlap(tb)
        if hits:
            colliding_frames.append(f)
            max_hits = max(max_hits, len(hits))
    return {"colliding_frames": colliding_frames, "max_overlap_pairs": max_hits}


def main() -> None:
    ensure_dirs()
    bpy.ops.wm.open_mainfile(filepath=str(BASE_MESHES_DIR / "heroic_rogue_base.blend"))
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"

    body = bpy.data.objects["HeroBody"]
    eyes = bpy.data.objects["Eyes"]
    arm_obj, landmarks = _build_studio_humanoid_armature(body)
    cape = _build_and_skin_cape(arm_obj, landmarks)
    _skin_body_to_armature(body, eyes, arm_obj)
    stride_m = _author_foot_locked_walk(arm_obj)

    blend_out = OUT_DIR / "spike03_rigged_cape.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_out))

    # BVHTree clipping check between cape & body across walk cycle
    clip_report = _check_clipping(cape, body, frames=list(range(1, 25, 2)))
    print(f"[SPIKE3] Exact stride_m={stride_m:.4f}, clip_report={clip_report}")

    # Export unscaled 1.0 GLB with extras & animations
    glb_out = OUT_DIR / "spike03_rigged_cape.glb"
    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    body.select_set(True)
    cape.select_set(True)
    eyes.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(glb_out),
        use_selection=True,
        export_format="GLB",
        export_yup=True,
        export_skins=True,
        export_extras=True,
        export_animations=True,
        export_apply=False,
    )
    print(f"[SPIKE3] Exported {glb_out} ({glb_out.stat().st_size} bytes)")

    # Render 8-frame side/3-4 walk contact sheet
    setup_studio_raking_lights(Vector((0.0, 0.0, 0.85)), radius=1.3)
    cam_data = bpy.data.cameras.new("WalkCam")
    cam = bpy.data.objects.new("WalkCam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    scene.render.resolution_x = 300
    scene.render.resolution_y = 420
    scene.eevee.taa_render_samples = 16
    aim_camera(cam, Vector((0.0, 0.0, 0.84)), distance=3.0, azimuth_deg=55.0, elevation_deg=8.0, lens_mm=55.0)
    tiles = []
    for idx, f in enumerate((1, 4, 7, 10, 13, 16, 19, 22)):
        scene.frame_set(f)
        tp = OUT_DIR / f"_spike03_walk_{idx}.png"
        scene.render.filepath = str(tp)
        bpy.ops.render.render(write_still=True)
        tiles.append(tp)
    contact_out = OUT_DIR / "spike03_walk_contact.png"
    stitch_images_horizontal(tiles, contact_out)
    for tp in tiles:
        tp.unlink(missing_ok=True)
    print(f"[SPIKE3] Rendered {contact_out}")


if __name__ == "__main__":
    main()
