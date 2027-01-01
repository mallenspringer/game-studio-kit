"""Rest-pose-invariant CC0 mocap retargeter (Quaternius UAL -> canonical MPFB2 game_engine rig).

Uses top-down world-quaternion delta retargeting with per-bone rest-direction alignment
(`d_dst.rotation_difference(d_src)`), so T-pose Quaternius clips automatically adduct
MPFB2's wide A-pose legs inward (zero bow-leggedness) and drop arms cleanly without
twist or splay.
"""

from __future__ import annotations

import math
from pathlib import Path

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from studio_humanoid_rig import set_arm_pose_anatomical

STUDIO_KIT_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_UAL_GLTF = (
    STUDIO_KIT_ROOT
    / "assets"
    / "character_kit"
    / "mocap"
    / "quaternius_ual"
    / "AnimationLibrary_Godot_Standard.gltf"
)

# Quaternius UAL `DEF-*` bone -> canonical renamed MPFB2 bone
UAL_TO_CANONICAL_BONES: dict[str, str] = {
    "DEF-hips": "Hips",
    "DEF-spine.001": "Spine",
    "DEF-spine.002": "Chest",
    "DEF-spine.003": "UpperChest",
    "DEF-neck": "Neck",
    "DEF-head": "Head",
    "DEF-shoulder.L": "Shoulder.L",
    "DEF-upper_arm.L": "UpperArm.L",
    "DEF-forearm.L": "LowerArm.L",
    "DEF-hand.L": "Hand.L",
    "DEF-shoulder.R": "Shoulder.R",
    "DEF-upper_arm.R": "UpperArm.R",
    "DEF-forearm.R": "LowerArm.R",
    "DEF-hand.R": "Hand.R",
    "DEF-thigh.L": "UpperLeg.L",
    "DEF-shin.L": "LowerLeg.L",
    "DEF-foot.L": "Foot.L",
    "DEF-toe.L": "Toes.L",
    "DEF-thigh.R": "UpperLeg.R",
    "DEF-shin.R": "LowerLeg.R",
    "DEF-foot.R": "Foot.R",
    "DEF-toe.R": "Toes.R",
}

# Add all 30 finger bones
for _side_ual, _side_mpfb in (("L", "l"), ("R", "r")):
    for _f_ual, _f_mpfb in (
        ("f_index", "index"),
        ("f_middle", "middle"),
        ("f_ring", "ring"),
        ("f_pinky", "pinky"),
        ("thumb", "thumb"),
    ):
        for _i in ("01", "02", "03"):
            UAL_TO_CANONICAL_BONES[f"DEF-{_f_ual}.{_i}.{_side_ual}"] = f"{_f_mpfb}_{_i}_{_side_mpfb}"

# Axial bones keep identity rest-direction alignment so Quaternius forward pelvis tilt
# never adds a permanent forward hunch to Hips/spine/neck/head.
AXIAL_IDENTITY_BONES = {"Hips", "Spine", "Chest", "UpperChest", "Neck", "Head"}

# Default JobTower clip mapping (target action name -> (source UAL action, in_place_y, cape_trail_deg))
DEFAULT_CLIP_MAP: dict[str, tuple[str, bool, float]] = {
    "idle_short": ("Idle_Loop", True, 9.0),
    "walk": ("Walk_Loop", True, 11.0),
    "run": ("Jog_Fwd_Loop", True, 18.0),
    "battle_idle": ("Sword_Idle", True, 10.5),
    "slash": ("Sword_Attack", True, 14.0),
    "interact": ("Interact", True, 10.0),
    "open_chest": ("PickUp_Table", True, 11.0),
    "talk": ("Idle_Talking_Loop", True, 9.0),
    "hit": ("Hit_Chest", True, 14.0),
    "death": ("Death01", True, 18.0),
    "cast": ("Spell_Simple_Shoot", True, 12.0),
}


def _topological_bone_order(arm_obj: bpy.types.Object, bone_names: set[str]) -> list[str]:
    ordered: list[str] = []
    visited: set[str] = set()

    def visit(b: bpy.types.Bone) -> None:
        if b.name in visited:
            return
        if b.parent is not None:
            visit(b.parent)
        visited.add(b.name)
        if b.name in bone_names:
            ordered.append(b.name)

    for b in arm_obj.data.bones:
        visit(b)
    return ordered


def _reset_pose(arm_obj: bpy.types.Object) -> None:
    for pb in arm_obj.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)


def _relax_cape(arm_obj: bpy.types.Object, trail_deg: float, wave_amp_deg: float, phase: float) -> None:
    """Orient cape chains toward world vertical (-Z) plus a chest-lean clearance floor so the
    cape drapes naturally at rest and ALWAYS clears the back, hips, and legs in motion."""
    mw3 = arm_obj.matrix_world.to_3x3()
    bpy.context.view_layer.update()
    # Compute torso forward pitch & rear-skirt clearance angle so the cape stays strictly behind
    # the back, flared tunic skirt, hips, and legs in run/battle/slash/idle_long
    chest_lean_deg = 0.0
    skirt_clr_deg = 0.0
    pb_h = arm_obj.pose.bones.get("Hips")
    pb_c = arm_obj.pose.bones.get("UpperChest") or arm_obj.pose.bones.get("Chest")
    pb_cape_c = arm_obj.pose.bones.get("Cape_C_01")
    if pb_h is not None and pb_c is not None:
        h_pos = arm_obj.matrix_world @ pb_h.head
        c_pos = arm_obj.matrix_world @ pb_c.head
        v_sp = c_pos - h_pos
        if v_sp.length > 1e-4:
            # Character faces -Y; forward pitch has v_sp.y < 0
            chest_lean_deg = math.degrees(math.atan2(-v_sp.y, max(1e-4, v_sp.z)))
        if pb_cape_c is not None:
            cp = arm_obj.matrix_world @ pb_cape_c.head
            skirt_ext = 0.145 + 0.025 * min(1.0, max(0.0, chest_lean_deg - 8.0) / 14.0)
            dy_back = (h_pos.y + skirt_ext) - cp.y
            dz_down = max(0.05, cp.z - h_pos.z)
            skirt_clr_deg = math.degrees(math.atan2(dy_back, dz_down))
    eff_trail_deg = max(trail_deg, max(0.0, chest_lean_deg) + 16.0, skirt_clr_deg)
    eff_trail_deg = min(52.0, eff_trail_deg)
    target_dir = Vector((0.0, math.sin(math.radians(eff_trail_deg)), -math.cos(math.radians(eff_trail_deg)))).normalized()
    for cn in ("L", "C", "R"):
        pb1 = arm_obj.pose.bones.get(f"Cape_{cn}_01")
        if pb1 is not None:
            pb1.rotation_mode = "QUATERNION"
            bpy.context.view_layer.update()
            cur_dir = (mw3 @ (pb1.tail - pb1.head))
            if cur_dir.length > 1e-5:
                q_delta_w = cur_dir.normalized().rotation_difference(target_dir)
                q_cur_w = (mw3 @ pb1.matrix.to_3x3()).to_quaternion().normalized()
                q_des_w = (q_delta_w @ q_cur_w).normalized()
                q_rest_w = (mw3 @ pb1.bone.matrix_local.to_3x3()).to_quaternion().normalized()
                par = pb1.parent
                if par is not None:
                    r_par_pose = (mw3 @ par.matrix.to_3x3()).to_quaternion().normalized()
                    r_par_rest = (mw3 @ par.bone.matrix_local.to_3x3()).to_quaternion().normalized()
                    r_inh = (r_par_pose @ r_par_rest.inverted() @ q_rest_w).normalized()
                else:
                    r_inh = q_rest_w
                pb1.rotation_quaternion = (r_inh.inverted() @ q_des_w).normalized()
        for ri in range(2, 5):
            pb = arm_obj.pose.bones.get(f"Cape_{cn}_{ri:02d}")
            if pb is None:
                continue
            pb.rotation_mode = "QUATERNION"
            ang = math.radians(math.sin(phase - ri * 0.7) * wave_amp_deg * 0.45)
            rest_q = pb.bone.matrix_local.to_quaternion()
            q_world = Quaternion((1.0, 0.0, 0.0), ang)
            pb.rotation_quaternion = rest_q.inverted() @ q_world @ rest_q


def _push_to_nla(arm_obj: bpy.types.Object, act: bpy.types.Action) -> None:
    ad = arm_obj.animation_data
    track = ad.nla_tracks.new()
    track.name = act.name
    start = int(round(act.frame_range[0]))
    strip = track.strips.new(act.name, start, act)
    strip.name = act.name
    ad.action = None


def _measure_foot_sole_offset(arm_obj: bpy.types.Object) -> float:
    """Distance from Foot bone tail down to Z=0.0 in rest pose."""
    for bn in ("Foot.L", "Foot.R"):
        b = arm_obj.data.bones.get(bn)
        if b is not None:
            return max(0.0, float((arm_obj.matrix_world @ b.tail_local).z))
    return 0.015


def _measure_clip_stride(arm_obj: bpy.types.Object, action_name: str, stance_tol_m: float = 0.045) -> float:
    act = bpy.data.actions.get(action_name)
    if act is None:
        return 0.0
    scene = bpy.context.scene
    prev_f = scene.frame_current
    prev_act = arm_obj.animation_data.action
    arm_obj.animation_data.action = act
    f0, f1 = int(round(act.frame_range[0])), int(round(act.frame_range[1]))
    strides = []
    for bn in ("Foot.L", "Foot.R"):
        pts = []
        for f in range(f0, f1 + 1):
            scene.frame_set(f)
            pb = arm_obj.pose.bones.get(bn)
            if pb is not None:
                pts.append((arm_obj.matrix_world @ pb.tail).copy())
        if pts:
            ys = [p.y for p in pts]
            strides.append((max(ys) - min(ys)) * 2.0)
    arm_obj.animation_data.action = prev_act
    scene.frame_set(prev_f)
    return round(sum(strides) / len(strides), 4) if strides else 0.0


# Reusable idle posture presets (world-space upright base + scaled breathing deltas)
IDLE_POSTURE_PRESETS: dict[str, dict[str, float]] = {
    "upright_ease": {
        "torso_pitch_deg": 0.0,
        "head_pitch_deg": 0.0,
        "leg_adduct_deg": 3.5,
        "knee_bend_deg": 4.0,
        "arm_drop_deg": 34.0,
        "arm_fwd_deg": 3.0,
        "elbow_flex_deg": -34.0,
        "arm_out_deg": 4.0,
        "breath_scale": 0.55,
        "leg_motion_scale": 0.12,
    },
    "heroic_attention": {
        "torso_pitch_deg": -2.5,
        "head_pitch_deg": -1.0,
        "leg_adduct_deg": 4.0,
        "knee_bend_deg": 2.0,
        "arm_drop_deg": 36.0,
        "arm_fwd_deg": 1.0,
        "elbow_flex_deg": -38.0,
        "arm_out_deg": 3.0,
        "breath_scale": 0.45,
        "leg_motion_scale": 0.10,
    },
    "rogue_prowl": {
        "torso_pitch_deg": 6.0,
        "head_pitch_deg": -4.0,
        "leg_adduct_deg": 2.0,
        "knee_bend_deg": 10.0,
        "arm_drop_deg": 28.0,
        "arm_fwd_deg": 8.0,
        "elbow_flex_deg": -22.0,
        "arm_out_deg": 6.0,
        "breath_scale": 0.60,
        "leg_motion_scale": 0.15,
    },
    "mystic_poise": {
        "torso_pitch_deg": -1.0,
        "head_pitch_deg": 0.0,
        "leg_adduct_deg": 4.0,
        "knee_bend_deg": 3.0,
        "arm_drop_deg": 32.0,
        "arm_fwd_deg": 5.0,
        "elbow_flex_deg": -28.0,
        "arm_out_deg": 4.0,
        "breath_scale": 0.50,
        "leg_motion_scale": 0.10,
    },
}


def apply_idle_posture_preset(
    dst_arm: bpy.types.Object,
    preset: str = "upright_ease",
    action_name: str = "idle_short",
    cape_trail_deg: float = 9.0,
) -> None:
    """Replace a retargeted idle clip's hunched base pose with a clean world-space upright stance
    while retaining scaled breathing sway and grounding the lowest foot sole at rest height."""
    cfg = IDLE_POSTURE_PRESETS.get(preset, IDLE_POSTURE_PRESETS["upright_ease"])
    act = bpy.data.actions.get(action_name)
    if act is None:
        return

    scene = bpy.context.scene
    prev_act = dst_arm.animation_data.action if dst_arm.animation_data else None
    prev_f = scene.frame_current
    dst_arm.animation_data_create()
    dst_arm.animation_data.action = act

    f0 = int(round(act.frame_range[0]))
    f1 = int(round(act.frame_range[1]))
    n_frames = max(1, f1 - f0)
    mw3 = dst_arm.matrix_world.to_3x3()
    foot_sole_z = _measure_foot_sole_offset(dst_arm)

    # 1. Sample per-frame relative breathing deltas from retargeted idle clip
    tracked_bones = [pb.name for pb in dst_arm.pose.bones if not pb.name.startswith("Cape_") and "Socket" not in pb.name]
    f0_rots: dict[str, Quaternion] = {}
    deltas: dict[int, dict[str, Quaternion]] = {}
    for f in range(f0, f1 + 1):
        scene.frame_set(f)
        if f == f0:
            for bn in tracked_bones:
                pb = dst_arm.pose.bones[bn]
                pb.rotation_mode = "QUATERNION"
                f0_rots[bn] = pb.rotation_quaternion.copy()
        d_map: dict[str, Quaternion] = {}
        for bn in tracked_bones:
            pb = dst_arm.pose.bones[bn]
            pb.rotation_mode = "QUATERNION"
            d_map[bn] = (f0_rots[bn].inverted() @ pb.rotation_quaternion).normalized()
        deltas[f] = d_map

    # 2. Construct clean upright base pose in world space (immune to local bone axis flips)
    def _world_to_local(pb: bpy.types.PoseBone, q_world: Quaternion) -> Quaternion:
        r = (mw3 @ pb.bone.matrix_local.to_3x3()).to_quaternion().normalized()
        return (r.inverted() @ q_world @ r).normalized()

    _reset_pose(dst_arm)
    ident = Quaternion((1.0, 0.0, 0.0, 0.0))

    torso_step = cfg["torso_pitch_deg"] / 3.0
    for bn in ("Spine", "Chest", "UpperChest"):
        pb = dst_arm.pose.bones.get(bn)
        if pb is not None:
            q_w = Euler((math.radians(torso_step), 0.0, 0.0), "XYZ").to_quaternion()
            pb.rotation_quaternion = _world_to_local(pb, q_w)

    # Counter MPFB2's natural forward neck rest tilt so face/visor gazes dead level forward
    pb_nk = dst_arm.pose.bones.get("Neck")
    if pb_nk is not None:
        q_w = Euler((math.radians(-4.0 + cfg["head_pitch_deg"] * 0.4), 0.0, 0.0), "XYZ").to_quaternion()
        pb_nk.rotation_quaternion = _world_to_local(pb_nk, q_w)
    pb_hd = dst_arm.pose.bones.get("Head")
    if pb_hd is not None:
        q_w = Euler((math.radians(4.0 + cfg["head_pitch_deg"] * 0.6), 0.0, 0.0), "XYZ").to_quaternion()
        pb_hd.rotation_quaternion = _world_to_local(pb_hd, q_w)

    # Straight upright legs with subtle adduction (narrowed from A-pose) & tiny knee softness
    add_deg = cfg["leg_adduct_deg"]
    kb_deg = cfg["knee_bend_deg"]
    for side, sgn in (("L", -1.0), ("R", 1.0)):
        pb_ul = dst_arm.pose.bones.get(f"UpperLeg.{side}")
        if pb_ul is not None:
            q_w = Euler((math.radians(-kb_deg * 0.5), math.radians(sgn * add_deg), 0.0), "XYZ").to_quaternion()
            pb_ul.rotation_quaternion = _world_to_local(pb_ul, q_w)
        pb_ll = dst_arm.pose.bones.get(f"LowerLeg.{side}")
        if pb_ll is not None:
            q_w = Euler((math.radians(kb_deg), 0.0, 0.0), "XYZ").to_quaternion()
            pb_ll.rotation_quaternion = _world_to_local(pb_ll, q_w)
        pb_ft = dst_arm.pose.bones.get(f"Foot.{side}")
        if pb_ft is not None:
            q_w = Euler((math.radians(-kb_deg * 0.5), math.radians(-sgn * add_deg), 0.0), "XYZ").to_quaternion()
            pb_ft.rotation_quaternion = _world_to_local(pb_ft, q_w)

    # Natural relaxed arms hanging comfortably beside the hips
    for side in ("L", "R"):
        set_arm_pose_anatomical(
            dst_arm,
            side,
            drop_deg=cfg["arm_drop_deg"],
            swing_forward_deg=cfg["arm_fwd_deg"],
            elbow_flex_deg=cfg["elbow_flex_deg"],
            out_deg=cfg["arm_out_deg"],
        )
    # Soft natural finger curl (avoid stiff splayed zombie hands)
    for sfx in ("l", "r"):
        for f_name, angs in (
            ("index", (16.0, 22.0, 12.0)),
            ("middle", (18.0, 24.0, 14.0)),
            ("ring", (20.0, 26.0, 16.0)),
            ("pinky", (22.0, 28.0, 18.0)),
        ):
            for seg, deg in zip(("01", "02", "03"), angs):
                pb_f = dst_arm.pose.bones.get(f"{f_name}_{seg}_{sfx}")
                if pb_f is not None:
                    pb_f.rotation_mode = "QUATERNION"
                    pb_f.rotation_quaternion = Euler((math.radians(deg), 0.0, 0.0), "XYZ").to_quaternion()

    base_rots: dict[str, Quaternion] = {
        bn: dst_arm.pose.bones[bn].rotation_quaternion.copy() for bn in tracked_bones
    }

    # 3. Write clean upright keyframes with scaled breathing sway & foot grounding
    leg_set = {"Hips", "UpperLeg.L", "UpperLeg.R", "LowerLeg.L", "LowerLeg.R", "Foot.L", "Foot.R", "Toes.L", "Toes.R"}
    finger_prefixes = ("index_", "middle_", "ring_", "pinky_", "thumb_")
    min_foot_z = 1e9
    hip_z_keys: list[tuple[int, Vector]] = []
    inv_hip = dst_arm.pose.bones["Hips"].bone.matrix_local.to_3x3().inverted() if "Hips" in dst_arm.pose.bones else Matrix.Identity(3)

    for f in range(f0, f1 + 1):
        phase = ((f - f0) / n_frames) * math.tau * 2.0
        for bn in tracked_bones:
            pb = dst_arm.pose.bones[bn]
            if any(bn.startswith(p) for p in finger_prefixes):
                sc = 0.0
            elif bn in leg_set:
                sc = cfg["leg_motion_scale"]
            else:
                sc = cfg["breath_scale"]
            pb.rotation_mode = "QUATERNION"
            pb.rotation_quaternion = (base_rots[bn] @ ident.slerp(deltas[f][bn], sc)).normalized()
            pb.keyframe_insert(data_path="rotation_quaternion", frame=f)

        dw = Vector((0.0, 0.0, math.sin(phase) * 0.002))
        if "Hips" in dst_arm.pose.bones:
            pb_h = dst_arm.pose.bones["Hips"]
            pb_h.location = inv_hip @ dw
            pb_h.keyframe_insert(data_path="location", frame=f)
        hip_z_keys.append((f, dw))

        _relax_cape(dst_arm, trail_deg=cape_trail_deg, wave_amp_deg=0.6, phase=phase)
        for cn in ("L", "C", "R"):
            for ri in range(1, 5):
                cpb = dst_arm.pose.bones.get(f"Cape_{cn}_{ri:02d}")
                if cpb is not None:
                    cpb.keyframe_insert(data_path="rotation_quaternion", frame=f)

        bpy.context.view_layer.update()
        for fbn in ("Foot.L", "Foot.R"):
            fpb = dst_arm.pose.bones.get(fbn)
            if fpb is not None:
                fz = (dst_arm.matrix_world @ fpb.tail).z
                if fz < min_foot_z:
                    min_foot_z = fz

    if "Hips" in dst_arm.pose.bones and min_foot_z < 1e8:
        z_shift = foot_sole_z - min_foot_z
        pb_h = dst_arm.pose.bones["Hips"]
        for f, dw in hip_z_keys:
            pb_h.location = inv_hip @ Vector((dw.x, dw.y, dw.z + z_shift))
            pb_h.keyframe_insert(data_path="location", frame=f)

    dst_arm.animation_data.action = prev_act
    scene.frame_set(prev_f)
    print(f"[POSTURE] Applied idle posture preset '{preset}' to '{action_name}' ({n_frames + 1} frames)")


def retarget_quaternius_clips(
    dst_arm: bpy.types.Object,
    ual_gltf_path: Path = DEFAULT_UAL_GLTF,
    clip_map: dict[str, tuple[str, bool, float]] | None = None,
    clear_existing_nla: bool = True,
    idle_posture: str | None = "upright_ease",
) -> dict[str, float]:
    """Import Quaternius UAL GLTF, retarget mapped clips onto `dst_arm`, push to NLA, clean up."""
    if not ual_gltf_path.exists():
        raise FileNotFoundError(f"Quaternius UAL GLTF not found: {ual_gltf_path}")

    clip_map = clip_map or DEFAULT_CLIP_MAP
    scene = bpy.context.scene
    scene.render.fps = 24

    before_objs = set(bpy.data.objects)
    before_acts = set(bpy.data.actions)

    bpy.ops.import_scene.gltf(filepath=str(ual_gltf_path))
    new_objs = [o for o in bpy.data.objects if o not in before_objs]
    new_acts = [a for a in bpy.data.actions if a not in before_acts]

    src_arm = next((o for o in new_objs if o.type == "ARMATURE"), None)
    if src_arm is None:
        raise RuntimeError("No Armature found inside Quaternius UAL GLTF.")

    # Build active bone mapping
    bone_pairs: list[tuple[str, str]] = []
    dst_mapped_set: set[str] = set()
    src_for_dst: dict[str, str] = {}
    for s_bn, d_bn in UAL_TO_CANONICAL_BONES.items():
        if s_bn in src_arm.data.bones and d_bn in dst_arm.data.bones:
            src_for_dst[d_bn] = s_bn
            dst_mapped_set.add(d_bn)
    ordered_dst = _topological_bone_order(dst_arm, dst_mapped_set)
    for d_bn in ordered_dst:
        bone_pairs.append((src_for_dst[d_bn], d_bn))

    # Precompute rest orientations & rest-direction alignment quaternions (dst_rest -> src_rest)
    src_rest_q: dict[str, Quaternion] = {}
    dst_rest_q: dict[str, Quaternion] = {}
    q_align_map: dict[str, Quaternion] = {}

    for s_bn, d_bn in bone_pairs:
        sb = src_arm.data.bones[s_bn]
        db = dst_arm.data.bones[d_bn]
        sr = (src_arm.matrix_world.to_3x3() @ sb.matrix_local.to_3x3()).to_quaternion().normalized()
        dr = (dst_arm.matrix_world.to_3x3() @ db.matrix_local.to_3x3()).to_quaternion().normalized()
        src_rest_q[s_bn] = sr
        dst_rest_q[d_bn] = dr
        if d_bn in AXIAL_IDENTITY_BONES:
            q_align_map[d_bn] = Quaternion((1.0, 0.0, 0.0, 0.0))
        else:
            d_src = (src_arm.matrix_world.to_3x3() @ (sb.tail_local - sb.head_local))
            d_dst = (dst_arm.matrix_world.to_3x3() @ (db.tail_local - db.head_local))
            if d_src.length > 1e-5 and d_dst.length > 1e-5:
                q_align_map[d_bn] = d_dst.normalized().rotation_difference(d_src.normalized())
            else:
                q_align_map[d_bn] = Quaternion((1.0, 0.0, 0.0, 0.0))

    src_hip_rest = src_arm.matrix_world @ src_arm.data.bones["DEF-hips"].head_local
    dst_hip_rest = dst_arm.matrix_world @ dst_arm.data.bones["Hips"].head_local
    hip_scale = float(dst_hip_rest.z / max(0.05, src_hip_rest.z))
    foot_sole_z = _measure_foot_sole_offset(dst_arm)

    dst_arm.animation_data_create()
    if clear_existing_nla:
        while len(dst_arm.animation_data.nla_tracks) > 0:
            dst_arm.animation_data.nla_tracks.remove(dst_arm.animation_data.nla_tracks[0])

    # Index imported actions by exact name or prefix (glTF importer sometimes preserves exact name)
    act_by_name = {a.name: a for a in new_acts}

    for dst_name, (src_name, in_place_y, cape_trail_deg) in clip_map.items():
        src_act = act_by_name.get(src_name)
        if src_act is None:
            print(f"[MOCAP] Skipping missing UAL action '{src_name}' for '{dst_name}'")
            continue

        old = bpy.data.actions.get(dst_name)
        if old is not None and old not in new_acts:
            bpy.data.actions.remove(old)
        dst_act = bpy.data.actions.new(dst_name)
        dst_act.use_fake_user = True

        src_arm.animation_data_create()
        src_arm.animation_data.action = src_act
        dst_arm.animation_data.action = dst_act

        f0 = int(round(src_act.frame_range[0]))
        f1 = int(round(src_act.frame_range[1]))
        n_frames = max(1, f1 - f0)

        min_foot_z = 1e9
        hip_z_keys: list[tuple[int, Vector]] = []

        for f in range(f0, f1 + 1):
            scene.frame_set(f)
            _reset_pose(dst_arm)

            # Evaluate top-down world rotations
            dst_pose_world_q: dict[str, Quaternion] = {}
            for s_bn, d_bn in bone_pairs:
                spb = src_arm.pose.bones[s_bn]
                dpb = dst_arm.pose.bones[d_bn]
                sr_pose = (src_arm.matrix_world.to_3x3() @ spb.matrix.to_3x3()).to_quaternion().normalized()
                q_src_world = sr_pose @ src_rest_q[s_bn].inverted()
                r_dst_desired = (q_src_world @ q_align_map[d_bn] @ dst_rest_q[d_bn]).normalized()

                # Inherited world rotation from parent
                parent_b = dpb.bone.parent
                if parent_b is not None and parent_b.name in dst_pose_world_q:
                    r_parent_pose = dst_pose_world_q[parent_b.name]
                    r_parent_rest = dst_rest_q[parent_b.name]
                    r_inherited = (r_parent_pose @ r_parent_rest.inverted() @ dst_rest_q[d_bn]).normalized()
                elif parent_b is not None:
                    p_rest = (dst_arm.matrix_world.to_3x3() @ parent_b.matrix_local.to_3x3()).to_quaternion().normalized()
                    r_inherited = (p_rest.inverted() @ dst_rest_q[d_bn]).normalized()
                    r_inherited = dst_rest_q[d_bn]
                else:
                    r_inherited = dst_rest_q[d_bn]

                dpb.rotation_mode = "QUATERNION"
                dpb.rotation_quaternion = (r_inherited.inverted() @ r_dst_desired).normalized()
                dst_pose_world_q[d_bn] = r_dst_desired

            # Retarget Hips translation (scaled by hip height ratio)
            spb_hip = src_arm.pose.bones["DEF-hips"]
            dpb_hip = dst_arm.pose.bones["Hips"]
            src_hip_world = src_arm.matrix_world @ spb_hip.head
            delta_world = (src_hip_world - src_hip_rest) * hip_scale
            if in_place_y:
                delta_world.y = 0.0
            local_loc = dpb_hip.bone.matrix_local.to_3x3().inverted() @ delta_world
            dpb_hip.location = local_loc
            hip_z_keys.append((f, delta_world.copy()))

            # Subtle cape trail & gentle wave (zero stiff board at rest)
            phase = ((f - f0) / n_frames) * math.tau * 2.0
            wave_amp = 0.6 if cape_trail_deg == 0.0 else 1.5
            _relax_cape(dst_arm, trail_deg=cape_trail_deg, wave_amp_deg=wave_amp, phase=phase)

            # Keyframe posed bones
            dst_f = 1 + (f - f0)
            for d_bn in ordered_dst:
                dpb = dst_arm.pose.bones[d_bn]
                dpb.keyframe_insert(data_path="rotation_quaternion", frame=dst_f)
            dpb_hip.keyframe_insert(data_path="location", frame=dst_f)
            for cn in ("L", "C", "R"):
                for ri in range(1, 5):
                    cpb = dst_arm.pose.bones.get(f"Cape_{cn}_{ri:02d}")
                    if cpb is not None:
                        cpb.keyframe_insert(data_path="rotation_quaternion", frame=dst_f)

            # Measure foot grounding after setting Hips location
            bpy.context.view_layer.update()
            for fbn in ("Foot.L", "Foot.R"):
                fpb = dst_arm.pose.bones.get(fbn)
                if fpb is not None:
                    fz = (dst_arm.matrix_world @ fpb.tail).z
                    if fz < min_foot_z:
                        min_foot_z = fz

        # Ground lowest stance foot sole cleanly at Z = foot_sole_z (skip death so body hits floor)
        if dst_name != "death" and min_foot_z < 1e8:
            z_shift = foot_sole_z - min_foot_z
            dpb_hip = dst_arm.pose.bones["Hips"]
            inv_hip = dpb_hip.bone.matrix_local.to_3x3().inverted()
            for f, dw in hip_z_keys:
                dst_f = 1 + (f - f0)
                dw_adj = Vector((dw.x, dw.y, dw.z + z_shift))
                dpb_hip.location = inv_hip @ dw_adj
                dpb_hip.keyframe_insert(data_path="location", frame=dst_f)

        _push_to_nla(dst_arm, dst_act)
        print(f"[MOCAP] Retargeted '{src_name}' -> '{dst_name}' ({n_frames + 1} frames)")

    # Remove imported temporary Quaternius objects & unused actions
    for o in new_objs:
        try:
            data = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            if isinstance(data, bpy.types.Mesh) and data.users == 0:
                bpy.data.meshes.remove(data, do_unlink=True)
            elif isinstance(data, bpy.types.Armature) and data.users == 0:
                bpy.data.armatures.remove(data, do_unlink=True)
        except Exception:
            pass
    for a in new_acts:
        if a.users == 0 or a.name not in clip_map:
            try:
                bpy.data.actions.remove(a, do_unlink=True)
            except Exception:
                pass

    # Replace hunched Quaternius Idle_Loop base with clean world-space upright stance
    if idle_posture and "idle_short" in bpy.data.actions:
        cape_deg = clip_map["idle_short"][2] if "idle_short" in clip_map else 9.0
        apply_idle_posture_preset(dst_arm, preset=idle_posture, action_name="idle_short", cape_trail_deg=cape_deg)

    walk_stride = _measure_clip_stride(dst_arm, "walk")
    run_stride = _measure_clip_stride(dst_arm, "run")
    dst_arm["studio_stride_walk"] = float(walk_stride)
    dst_arm["studio_stride_run"] = float(run_stride)
    return {"walk": walk_stride, "run": run_stride}
