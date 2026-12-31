"""Shared biomechanics & analytical 2-bone leg IK locomotion for StudioHumanoidRig.

Authors 9 NLA-pushed Actions (exported together in glTF 2.0):
  idle_short, walk, run, battle_idle, slash, interact, open_chest, talk, hit
and writes exact physical stride lengths (`studio_stride_walk`, `studio_stride_run`) onto `arm_obj`.
"""

from __future__ import annotations

import math

import bpy
from mathutils import Vector

from studio_humanoid_rig import (
    STUDIO_HERO_HEIGHT_M,
    set_arm_pose_anatomical,
    set_pose_world_euler,
)


def _reset_pose(arm_obj: bpy.types.Object) -> None:
    for pb in arm_obj.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)


def _key_all_bones(arm_obj: bpy.types.Object, frame: int) -> None:
    for pb in arm_obj.pose.bones:
        pb.keyframe_insert(data_path="rotation_quaternion", frame=frame)
        if pb.name == "Hips":
            pb.keyframe_insert(data_path="location", frame=frame)


def _solve_sagittal_leg_ik(
    hip_y: float,
    hip_z: float,
    ankle_y: float,
    ankle_z: float,
    l1: float,
    l2: float,
) -> tuple[float, float]:
    """Analytical 2-bone IK in the sagittal plane (character faces -Y, +Z up).

    Returns (thigh_pitch_rx, knee_flex_rx) in character-space radians:
      - Negative thigh_pitch_rx swings leg forward (-Y)
      - Positive knee_flex_rx bends shin backward (+Y)
    """
    dy = ankle_y - hip_y
    dz = ankle_z - hip_z
    dist = math.hypot(dy, dz)
    max_reach = (l1 + l2) * 0.992
    min_reach = abs(l1 - l2) + 0.02
    d = max(min_reach, min(max_reach, dist))

    # Angle from straight-down (-Z) toward forward (-Y)
    base_angle = math.atan2(-dy, -dz)
    cos_hip = max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / (2.0 * l1 * d)))
    hip_offset = math.acos(cos_hip)
    cos_knee = max(-1.0, min(1.0, (l1 * l1 + l2 * l2 - d * d) / (2.0 * l1 * l2)))
    knee_bend = math.pi - math.acos(cos_knee)

    # World X rotation: rotating (0,0,-1) by -rx moves it toward (0,-sin(rx),-cos(rx)) (forward -Y)
    thigh_rx = -(base_angle + hip_offset)
    knee_rx = knee_bend
    return thigh_rx, knee_rx


def _begin_action(arm_obj: bpy.types.Object, name: str) -> bpy.types.Action:
    old = bpy.data.actions.get(name)
    if old is not None:
        bpy.data.actions.remove(old)
    act = bpy.data.actions.new(name)
    act.use_fake_user = True
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act
    return act


def _push_to_nla(arm_obj: bpy.types.Object, act: bpy.types.Action) -> None:
    ad = arm_obj.animation_data
    track = ad.nla_tracks.new()
    track.name = act.name
    start = int(act.frame_range[0])
    strip = track.strips.new(act.name, start, act)
    strip.name = act.name
    ad.action = None


def _relax_cape(arm_obj: bpy.types.Object, extra_pitch: float = 0.0, wave_amp: float = 0.0, phase: float = 0.0) -> None:
    # Bone rotations accumulate down the connected chain, so pitch primarily at row 01
    # and add tiny wave ripples on rows 02..04 so the cape drapes smoothly downward.
    for cn in ("L", "C", "R"):
        for ri in range(1, 5):
            if ri == 1:
                sway = math.radians(4.0) + extra_pitch
            else:
                sway = math.sin(phase - ri * 0.7) * wave_amp * 0.45
            set_pose_world_euler(arm_obj, f"Cape_{cn}_{ri:02d}", rx=sway)


def _author_locomotion_clip(
    arm_obj: bpy.types.Object,
    name: str,
    frames: int,
    stance_stride_m: float,
    stance_frac: float,
    swing_lift_m: float,
    hip_drop_m: float,
    hip_bob_m: float,
    forward_lean: float,
    arm_swing_deg: float,
    elbow_base_deg: float,
    elbow_pump_deg: float,
    cape_trail_deg: float,
) -> float:
    """Author a zero-skate analytical 2-bone IK walk or run cycle and return exact stride_m."""
    act = _begin_action(arm_obj, name)
    exact_stride_m = stance_stride_m / stance_frac

    b_hip = arm_obj.data.bones["UpperLeg.L"]
    b_knee = arm_obj.data.bones["LowerLeg.L"]
    b_foot = arm_obj.data.bones["Foot.L"]
    l1 = (b_hip.head_local - b_knee.head_local).length
    l2 = (b_knee.head_local - b_foot.head_local).length
    rest_hip_y = b_hip.head_local.y
    rest_hip_z = b_hip.head_local.z
    rest_ankle_z = b_foot.head_local.z

    for fi in range(frames + 1):
        f = 1 + fi
        u_cycle = (fi / frames) % 1.0
        phase = u_cycle * math.tau
        _reset_pose(arm_obj)

        hips_pb = arm_obj.pose.bones["Hips"]
        # Pelvis vertical bounce (2 cycles per stride), lateral shift over stance leg
        bob = math.sin(phase * 2.0 - math.pi * 0.5) * hip_bob_m - hip_drop_m
        sway_x = math.sin(phase) * (0.014 if swing_lift_m < 0.12 else 0.018)
        # Hips local axes: set via world-offset delta translated to rest local
        hips_pb.location = hips_pb.bone.matrix_local.to_3x3().inverted() @ Vector((sway_x, 0.0, bob))
        set_pose_world_euler(arm_obj, "Hips", rx=forward_lean * 0.35, ry=math.sin(phase) * 0.03, rz=math.sin(phase) * 0.065)
        set_pose_world_euler(arm_obj, "Spine", rx=forward_lean * 0.30, rz=-math.sin(phase) * 0.035)
        set_pose_world_euler(arm_obj, "Chest", rx=forward_lean * 0.35, rz=-math.sin(phase) * 0.065)
        set_pose_world_euler(arm_obj, "Head", rx=-forward_lean * 0.65, rz=math.sin(phase) * 0.025)

        cur_hip_y = rest_hip_y
        cur_hip_z = rest_hip_z + bob

        for sfx, phase_off in (("L", 0.0), ("R", 0.5)):
            u = (u_cycle + phase_off) % 1.0
            if u <= stance_frac:
                # Planted stance phase: linear constant backward velocity on Z=rest_ankle_z (ZERO SKATING!)
                t = u / stance_frac
                ankle_y = -stance_stride_m * 0.5 + t * stance_stride_m
                ankle_z = rest_ankle_z
                # Heel-strike (+12°) -> flat (0°) -> toe-off (-18°)
                if t < 0.22:
                    foot_world_pitch = math.radians(12.0 * (1.0 - t / 0.22))
                elif t > 0.72:
                    foot_world_pitch = math.radians(-18.0 * ((t - 0.72) / 0.28))
                else:
                    foot_world_pitch = 0.0
            else:
                # Swing phase: smooth forward return with parabolic ground clearance arc
                t = (u - stance_frac) / (1.0 - stance_frac)
                ankle_y = stance_stride_m * 0.5 - t * stance_stride_m
                ankle_z = rest_ankle_z + math.sin(t * math.pi) * swing_lift_m
                foot_world_pitch = math.radians(-10.0 * (1.0 - t) + 10.0 * t)

            thigh_rx, knee_rx = _solve_sagittal_leg_ik(cur_hip_y, cur_hip_z, ankle_y, ankle_z, l1, l2)
            # Foot pitch cancels net leg pitch so sole tracks foot_world_pitch
            ankle_rx = foot_world_pitch - (thigh_rx + knee_rx)
            set_pose_world_euler(arm_obj, f"UpperLeg.{sfx}", rx=thigh_rx)
            set_pose_world_euler(arm_obj, f"LowerLeg.{sfx}", rx=knee_rx)
            set_pose_world_euler(arm_obj, f"Foot.{sfx}", rx=ankle_rx)

        # Arms: anatomical drop from A-pose down along torso sides, pure sagittal swing opposite legs
        for sfx, ph in (("L", phase), ("R", phase + math.pi)):
            swing = math.sin(ph)
            elbow_deg = elbow_base_deg + max(0.0, swing) * elbow_pump_deg
            set_arm_pose_anatomical(
                arm_obj,
                sfx,
                drop_deg=36.0,
                swing_forward_deg=swing * arm_swing_deg,
                elbow_flex_deg=elbow_deg,
                out_deg=4.0,
                wrist_curl_deg=6.0,
            )

        _relax_cape(
            arm_obj,
            extra_pitch=math.radians(cape_trail_deg),
            wave_amp=math.radians(3.5),
            phase=phase * 2.0,
        )
        _key_all_bones(arm_obj, f)

    _push_to_nla(arm_obj, act)
    return round(exact_stride_m, 4)


def _author_idle_clip(arm_obj: bpy.types.Object, name: str, frames: int, combat: bool) -> None:
    act = _begin_action(arm_obj, name)
    for fi in range(frames + 1):
        f = 1 + fi
        ph = (fi / frames) * math.tau
        br = math.sin(ph)
        _reset_pose(arm_obj)

        hip_bob = (-0.018 if combat else 0.0) + br * 0.004
        hips_pb = arm_obj.pose.bones["Hips"]
        hips_pb.location = hips_pb.bone.matrix_local.to_3x3().inverted() @ Vector((0.0, 0.0, hip_bob))
        set_pose_world_euler(arm_obj, "Hips", rx=0.05 if combat else 0.01, rz=math.radians(-10.0) if combat else 0.0)
        set_pose_world_euler(arm_obj, "Chest", rx=(0.06 if combat else 0.0) + br * 0.018, rz=math.radians(8.0) if combat else 0.0)
        set_pose_world_euler(arm_obj, "Head", rx=-0.06 if combat else br * 0.012)

        for sfx in ("L", "R"):
            if combat:
                set_pose_world_euler(arm_obj, f"UpperLeg.{sfx}", rx=math.radians(-14.0 if sfx == "L" else 8.0))
                set_pose_world_euler(arm_obj, f"LowerLeg.{sfx}", rx=math.radians(22.0))
                set_pose_world_euler(arm_obj, f"Foot.{sfx}", rx=math.radians(-8.0 if sfx == "L" else -30.0))
                set_arm_pose_anatomical(
                    arm_obj,
                    sfx,
                    drop_deg=34.0,
                    swing_forward_deg=24.0 if sfx == "L" else 16.0,
                    elbow_flex_deg=68.0 if sfx == "L" else 52.0,
                    out_deg=6.0,
                )
            else:
                set_arm_pose_anatomical(
                    arm_obj,
                    sfx,
                    drop_deg=38.0,
                    swing_forward_deg=-br * 1.2,
                    elbow_flex_deg=14.0 + br * 1.5,
                    out_deg=3.0,
                )

        _relax_cape(arm_obj, extra_pitch=math.radians(4.0 if combat else 2.0), wave_amp=math.radians(1.8), phase=ph)
        _key_all_bones(arm_obj, f)
    _push_to_nla(arm_obj, act)


def _author_oneshot_action(arm_obj: bpy.types.Object, name: str, frames: int, pose_fn) -> None:
    act = _begin_action(arm_obj, name)
    for fi in range(frames + 1):
        f = 1 + fi
        p = fi / frames
        _reset_pose(arm_obj)
        # Default relaxed arms down before action modifier
        set_arm_pose_anatomical(arm_obj, "L", drop_deg=36.0, swing_forward_deg=0.0, elbow_flex_deg=12.0, out_deg=3.0)
        set_arm_pose_anatomical(arm_obj, "R", drop_deg=36.0, swing_forward_deg=0.0, elbow_flex_deg=12.0, out_deg=3.0)
        pose_fn(arm_obj, p)
        _relax_cape(arm_obj, extra_pitch=math.radians(8.0 * math.sin(p * math.pi)), wave_amp=math.radians(2.0), phase=p * math.tau)
        _key_all_bones(arm_obj, f)
    _push_to_nla(arm_obj, act)


def _pose_slash(arm: bpy.types.Object, p: float) -> None:
    arc = math.sin(p * math.pi)
    if p < 0.30:
        t = p / 0.30
        set_pose_world_euler(arm, "Chest", rz=math.radians(-28.0 * t), rx=math.radians(-8.0 * t))
        set_arm_pose_anatomical(
            arm, "R", drop_deg=36.0, swing_forward_deg=105.0 * t, elbow_flex_deg=35.0 * t, out_deg=14.0 * t
        )
    elif p < 0.62:
        t = (p - 0.30) / 0.32
        set_pose_world_euler(arm, "Chest", rz=math.radians(-28.0 + 62.0 * t), rx=math.radians(14.0 * t))
        set_arm_pose_anatomical(
            arm, "R", drop_deg=36.0, swing_forward_deg=105.0 - 135.0 * t, elbow_flex_deg=24.0, out_deg=8.0
        )
    else:
        t = 1.0 - (p - 0.62) / 0.38
        set_pose_world_euler(arm, "Chest", rz=math.radians(34.0 * t), rx=math.radians(14.0 * t))
        set_arm_pose_anatomical(
            arm, "R", drop_deg=36.0, swing_forward_deg=-30.0 * t, elbow_flex_deg=12.0 + 12.0 * t, out_deg=4.0
        )
    set_arm_pose_anatomical(
        arm, "L", drop_deg=36.0, swing_forward_deg=-18.0 * arc, elbow_flex_deg=24.0 * arc + 10.0, out_deg=4.0
    )


def _pose_interact(arm: bpy.types.Object, p: float) -> None:
    arc = math.sin(p * math.pi)
    set_pose_world_euler(arm, "Chest", rx=math.radians(10.0 * arc))
    set_arm_pose_anatomical(
        arm, "R", drop_deg=36.0, swing_forward_deg=62.0 * arc, elbow_flex_deg=26.0 * arc + 10.0, out_deg=4.0
    )


def _pose_open_chest(arm: bpy.types.Object, p: float) -> None:
    arc = math.sin(p * math.pi)
    hips_pb = arm.pose.bones["Hips"]
    hips_pb.location = hips_pb.bone.matrix_local.to_3x3().inverted() @ Vector((0.0, 0.0, -0.055 * arc))
    set_pose_world_euler(arm, "Chest", rx=math.radians(18.0 * arc))
    for sfx in ("L", "R"):
        set_arm_pose_anatomical(
            arm, sfx, drop_deg=36.0, swing_forward_deg=78.0 * arc, elbow_flex_deg=30.0 * arc + 10.0, out_deg=8.0
        )


def _pose_talk(arm: bpy.types.Object, p: float) -> None:
    arc = math.sin(p * math.pi)
    nod = math.sin(p * math.tau * 1.5) * math.radians(8.0) * arc
    set_pose_world_euler(arm, "Head", rx=nod)
    set_arm_pose_anatomical(
        arm, "R", drop_deg=36.0, swing_forward_deg=42.0 * arc, elbow_flex_deg=58.0 * arc + 10.0, out_deg=4.0
    )


def _pose_hit(arm: bpy.types.Object, p: float) -> None:
    arc = math.sin(p * math.pi)
    set_pose_world_euler(arm, "Chest", rx=math.radians(-24.0 * arc))
    set_pose_world_euler(arm, "Head", rx=math.radians(-16.0 * arc))
    set_arm_pose_anatomical(arm, "L", drop_deg=36.0, swing_forward_deg=22.0 * arc, elbow_flex_deg=26.0 * arc + 10.0, out_deg=6.0)
    set_arm_pose_anatomical(arm, "R", drop_deg=36.0, swing_forward_deg=22.0 * arc, elbow_flex_deg=26.0 * arc + 10.0, out_deg=6.0)


def author_shared_clips(arm_obj: bpy.types.Object) -> dict[str, float]:
    """Author all 9 shared humanoid clips, push to NLA tracks, and write stride extras."""
    scene = bpy.context.scene
    scene.render.fps = 24
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="POSE")

    arm_obj.animation_data_create()
    while len(arm_obj.animation_data.nla_tracks) > 0:
        arm_obj.animation_data.nla_tracks.remove(arm_obj.animation_data.nla_tracks[0])

    _author_idle_clip(arm_obj, "idle_short", frames=48, combat=False)
    walk_stride = _author_locomotion_clip(
        arm_obj,
        name="walk",
        frames=24,
        stance_stride_m=0.52,
        stance_frac=0.52,
        swing_lift_m=0.075,
        hip_drop_m=0.028,
        hip_bob_m=0.012,
        forward_lean=math.radians(4.0),
        arm_swing_deg=18.0,
        elbow_base_deg=14.0,
        elbow_pump_deg=12.0,
        cape_trail_deg=6.0,
    )
    run_stride = _author_locomotion_clip(
        arm_obj,
        name="run",
        frames=18,
        stance_stride_m=0.64,
        stance_frac=0.38,
        swing_lift_m=0.17,
        hip_drop_m=0.036,
        hip_bob_m=0.020,
        forward_lean=math.radians(14.0),
        arm_swing_deg=38.0,
        elbow_base_deg=54.0,
        elbow_pump_deg=18.0,
        cape_trail_deg=16.0,
    )
    _author_idle_clip(arm_obj, "battle_idle", frames=48, combat=True)
    _author_oneshot_action(arm_obj, "slash", frames=20, pose_fn=_pose_slash)
    _author_oneshot_action(arm_obj, "interact", frames=18, pose_fn=_pose_interact)
    _author_oneshot_action(arm_obj, "open_chest", frames=24, pose_fn=_pose_open_chest)
    _author_oneshot_action(arm_obj, "talk", frames=28, pose_fn=_pose_talk)
    _author_oneshot_action(arm_obj, "hit", frames=14, pose_fn=_pose_hit)

    bpy.ops.object.mode_set(mode="OBJECT")

    arm_obj["studio_rig_version"] = 2
    arm_obj["studio_target_height_m"] = float(STUDIO_HERO_HEIGHT_M)
    arm_obj["studio_stride_walk"] = float(walk_stride)
    arm_obj["studio_stride_run"] = float(run_stride)
    return {"walk": walk_stride, "run": run_stride}
