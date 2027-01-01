"""Phase B verification: bare heroic_rogue_v3_base.blend + Quaternius CC0 mocap retarget."""

from __future__ import annotations

import sys
from pathlib import Path

import bpy

THIS_DIR = Path(__file__).resolve().parent
RIG_LIB = THIS_DIR.parent
SRC_DIR = RIG_LIB / "src"
OUT_DIR = THIS_DIR / "out"
STUDIO_KIT = RIG_LIB.parents[2]
BASE_OUT = STUDIO_KIT / "assets" / "character_kit" / "base_meshes" / "heroic_rogue_v3_base.blend"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from studio_mocap_retarget import retarget_quaternius_clips
from studio_mpfb_rig import STUDIO_HERO_HEIGHT_M, create_mpfb_heroic_rigged_base


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    BASE_OUT.parent.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    scene.render.engine = "BLENDER_EEVEE"

    body, eyes, arm_obj = create_mpfb_heroic_rigged_base(
        gender=0.72,
        age=0.46,
        muscle=0.62,
        weight=0.40,
        proportions=0.55,
        head_scale=1.03,
        hand_scale=1.00,
        foot_scale=1.00,
        target_height=STUDIO_HERO_HEIGHT_M,
    )
    bpy.ops.wm.save_as_mainfile(filepath=str(BASE_OUT))
    print(f"[PHASE_B] Saved bare base mesh -> {BASE_OUT}")

    strides = retarget_quaternius_clips(arm_obj)
    verify_blend = OUT_DIR / "rig_v3_bare_verify.blend"
    verify_glb = OUT_DIR / "rig_v3_bare_verify.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(verify_blend))
    print(f"[PHASE_B] Saved {verify_blend} strides={strides}")

    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    body.select_set(True)
    eyes.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(verify_glb),
        use_selection=True,
        export_format="GLB",
        export_yup=True,
        export_skins=True,
        export_extras=True,
        export_animations=True,
        export_animation_mode="NLA_TRACKS",
        export_apply=False,
    )
    print(f"[PHASE_B] Exported {verify_glb} ({verify_glb.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
