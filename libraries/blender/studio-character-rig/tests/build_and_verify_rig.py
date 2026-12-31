"""Build & export reference v2 rigged humanoid + 9 shared clips for Phase 2 QA."""

from __future__ import annotations

import sys
from pathlib import Path

import bpy

THIS_DIR = Path(__file__).resolve().parent
LIB_SRC = THIS_DIR.parent / "src"
REPO_ROOT = THIS_DIR.parents[3]
BASE_BLEND = REPO_ROOT / "assets" / "character_kit" / "base_meshes" / "heroic_rogue_base.blend"
OUT_DIR = THIS_DIR / "out"

if str(LIB_SRC) not in sys.path:
    sys.path.insert(0, str(LIB_SRC))

from studio_humanoid_rig import (
    STUDIO_HERO_HEIGHT_M,
    build_and_skin_cape,
    build_studio_humanoid_armature,
    rescale_mesh_to_height,
    skin_body_and_eyes,
)
from studio_locomotion import author_shared_clips


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(BASE_BLEND))
    body = bpy.data.objects["HeroBody"]
    eyes = bpy.data.objects.get("Eyes")

    rescale_mesh_to_height(body, eyes, STUDIO_HERO_HEIGHT_M)
    arm_obj, landmarks = build_studio_humanoid_armature(body)
    cape = build_and_skin_cape(arm_obj, body, landmarks, min_clearance_m=0.042)
    skin_body_and_eyes(body, eyes, arm_obj, max_influences=4)
    strides = author_shared_clips(arm_obj)

    blend_out = OUT_DIR / "studio_rig_reference.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_out))
    print(f"[RIG_TEST] Saved {blend_out} strides={strides}")

    glb_out = OUT_DIR / "studio_rig_reference.glb"
    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    body.select_set(True)
    cape.select_set(True)
    if eyes is not None:
        eyes.select_set(True)

    bpy.ops.export_scene.gltf(
        filepath=str(glb_out),
        use_selection=True,
        export_format="GLB",
        export_yup=True,
        export_skins=True,
        export_extras=True,
        export_animations=True,
        export_animation_mode="NLA_TRACKS",
        export_apply=False,
    )
    print(f"[RIG_TEST] Exported {glb_out} ({glb_out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
