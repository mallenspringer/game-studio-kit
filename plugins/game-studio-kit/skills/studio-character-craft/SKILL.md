---
name: studio-character-craft
description: Build hand-painted tabletop miniature-grade 3D characters for Godot 4.7 using the studio v2 pipeline (MPFB2 CC0 base meshes, studio-character-rig 39-bone SkeletonProfileHumanoid + SpringBone cape, studio-character-sculpt hair/garments/1024px Normal+Cavity bake, and studio-blender-mcp visual critique & QA gates).
---

# Studio Character Craft (v2 Pipeline)

Use this workflow when authoring or upgrading any hero, NPC, or humanoid boss miniature instead of stacking procedural `bmesh` spheres/tubes.

## 1. Base Mesh & Proportions
Start from `game-studio-kit/assets/character_kit/base_meshes/` (`heroic_male_base.blend`, `heroic_female_base.blend`, or `heroic_rogue_base.blend`), normalized to **`STUDIO_HERO_HEIGHT_M = 1.52`** (`min_z = 0.0`, `scale = (1,1,1)`).

## 2. Canonical Rig (`studio-character-rig`)
- `build_studio_humanoid_armature(body)` → 39-bone `SkeletonProfileHumanoid`-compatible rig with a **3×4 cape bone grid** (`Cape_{L,C,R}_01..04`).
- `build_and_skin_cape(arm, body, landmarks, min_clearance_m=0.044)` → conformal cape with outward body clearance for live Godot 4.7 `SpringBoneSimulator3D`.
- `skin_body_and_eyes(body, eyes, arm, max_influences=4)`.

## 3. Sculpted Hair, Conformal Garments & Weapons (`studio-character-sculpt`)
- **Hair:** `groom_hair_preset(body, arm, preset=...)` uses dense `POLY` Catmull-Rom curves projected per-sample onto the scalp (never `NURBS`, which pull inward on the back dome!).
- **Garments:** Use `build_tunic_jerkin`, `build_trousers`, `build_laced_boots(..., return_laces=True)`, `build_bracers_and_gloves`, `build_belt_and_pouches(..., return_trim=True)`, `build_hood_cowl`, `build_rogue_facemask`, and `build_rogue_spaulders` — all lockstep-weighted via `DATA_TRANSFER`.
- **Weapons/Props:** Parent rigidly to `WeaponSocket.{L,R}` / `SheathSocket.{L,R}` bones (`parent_type='BONE'`).

## 4. UV Atlas, 1024px Normal/Cavity Bake & Animations
- `pack_unified_paint_uvs(export_meshes)` → non-overlapping `TEXCOORD_0` atlas for Paintshop brushwork.
- `bake_character_detail_maps(bake_meshes, out_dir, resolution=1024, samples=12)` → Tangent-Space Normal + packed RGB Cavity/AO/Edge (R=Cycles AO, G=Crevice wash, B=Edge drybrush).
- `apply_baked_maps_to_materials(export_meshes, norm_img, cav_img)` → glTF `normalTexture` + `occlusionTexture`.
- `author_shared_clips(arm)` → 9 NLA-pushed clips + `studio_stride_walk` / `studio_stride_run` glTF extras, plus class-specific `idle_long` / `battle_intro`.

## 5. Mandatory `studio-blender-mcp` QA Gates
1. `inspect_weights(max_influences=4)` → `0` unweighted verts, `0` over 4 influences.
2. `check_clipping` on `walk` and `run` → `0` colliding frames for cape vs body/armor/legs.
3. `inspect_foot_contact` on `walk` and `run` → `passed: true`.
4. Visually inspect `render_turntable`, `render_closeup(face/hair/boots)`, and `render_anim_contact_sheet(walk/run/slash)` with `read_file` before committing.

## 6. Unscaled Godot 4.7 Export
Export with `export_apply=False`, `export_skins=True`, `export_extras=True`, `export_animations=True`, `export_animation_mode="NLA_TRACKS"`, `export_yup=True`. Never rescale the armature in Godot (`SpringBoneSimulator3D` requires `Vector3.One` across the ancestor chain).
