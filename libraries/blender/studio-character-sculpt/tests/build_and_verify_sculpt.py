"""Build & export fully clothed, haired, booted, baked v2 reference miniature for Phase 3 QA."""

from __future__ import annotations

import sys
from pathlib import Path

import bpy

THIS_DIR = Path(__file__).resolve().parent
SCULPT_SRC = THIS_DIR.parent / "src"
REPO_ROOT = THIS_DIR.parents[3]
RIG_SRC = REPO_ROOT / "libraries" / "blender" / "studio-character-rig" / "src"
BASE_BLEND = REPO_ROOT / "assets" / "character_kit" / "base_meshes" / "heroic_rogue_base.blend"
OUT_DIR = THIS_DIR / "out"

for p in (str(RIG_SRC), str(SCULPT_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from studio_garments import (
    build_belt_and_pouches,
    build_bracers_and_gloves,
    build_hood_cowl,
    build_laced_boots,
    build_trousers,
    build_tunic_jerkin,
)
from studio_hair_groom import groom_hair_preset
from studio_humanoid_rig import (
    STUDIO_HERO_HEIGHT_M,
    build_and_skin_cape,
    build_studio_humanoid_armature,
    rescale_mesh_to_height,
    skin_body_and_eyes,
)
from studio_locomotion import author_shared_clips
from studio_map_baker import (
    apply_baked_maps_to_materials,
    bake_character_detail_maps,
    pack_unified_paint_uvs,
)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(BASE_BLEND))
    body = bpy.data.objects["HeroBody"]
    eyes = bpy.data.objects.get("Eyes")

    rescale_mesh_to_height(body, eyes, STUDIO_HERO_HEIGHT_M)
    arm_obj, landmarks = build_studio_humanoid_armature(body)
    cape = build_and_skin_cape(arm_obj, body, landmarks, min_clearance_m=0.044)
    skin_body_and_eyes(body, eyes, arm_obj, max_influences=4)

    hair = groom_hair_preset(body, arm_obj, preset="rogue_swept", base_radius=0.020)
    tunic = build_tunic_jerkin(body, arm_obj)
    trousers = build_trousers(body, arm_obj)
    boots = build_laced_boots(body, arm_obj)
    bracers = build_bracers_and_gloves(body, arm_obj)
    belt = build_belt_and_pouches(body, arm_obj)
    hood = build_hood_cowl(body, arm_obj, pulled_up=False)

    all_meshes = [body, hair, tunic, trousers, boots, bracers, belt, hood, cape]
    if eyes is not None:
        all_meshes.append(eyes)

    pack_unified_paint_uvs(all_meshes, margin=0.008)
    norm_img, cav_img = bake_character_detail_maps(all_meshes, OUT_DIR, prefix="rogue_sculpt", resolution=1024, samples=8)
    apply_baked_maps_to_materials(all_meshes, norm_img, cav_img)

    strides = author_shared_clips(arm_obj)

    blend_out = OUT_DIR / "studio_sculpt_reference.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_out))
    print(f"[SCULPT_TEST] Saved {blend_out} meshes={len(all_meshes)} strides={strides}")

    glb_out = OUT_DIR / "studio_sculpt_reference.glb"
    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    for m in all_meshes:
        m.select_set(True)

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
    print(f"[SCULPT_TEST] Exported {glb_out} ({glb_out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
