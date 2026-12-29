# `studio-miniature-sculpt` — Agent API

Reusable headless **Blender 5.2+ LTS** sculpting and painting library for producing detailed, organic **tabletop miniature** `.glb` assets with **zero `VIEW_3D` UI context required**.

## 4-Stage Pipeline

1. **Voxel-Remesh Organic Anatomy** — `voxel_sculpt_part(...)` fuses overlapping `bmesh` muscle/garment volumes via `REMESH(VOXEL) -> SMOOTH -> DECIMATE`, then assigns clean UVs afterward (since `VOXEL` remeshing strips pre-existing UVs).
2. **Headless Cloth Physics Simulation** — `build_collision_proxy(...)` + `simulate_and_bake_cloth(...)` steps Blender's real `CLOTH` + `COLLISION` + `WIND` solver via `scene.frame_set(f)` (no `ptcache.bake` or UI area needed!), transforms draped verts back into parent local space, and applies `SOLIDIFY` + `SUBSURF`.
3. **Shrinkwrap Conformal Gear** — `shrinkwrap_gear_part(...)` fits belts, baldrics, pauldrons, bracers & masks tightly over the sculpted body (`NEAREST_SURFACEPOINT`, `OUTSIDE_SURFACE`) with `SOLIDIFY` + `BEVEL`.
4. **Whole-Character `BVHTree` Paint Bake** — `bake_miniature_paint_job(root_objs, ray_count=32, max_ao_dist=0.26)` raycasts 32 Fibonacci-hemisphere rays across the assembled figure for deep cool oil-wash contact AO, discrete convex curvature for warm `'Eavy Metal` dry-brush edge highlights, and zenithal warm/cool hue shifts written to `BYTE_COLOR` corner attribute `"Color"` (`glTF COLOR_0`).

## Quick Import

```python
import sys
from pathlib import Path

sys.path.insert(0, r"C:\Users\Michael\Documents\00 - apps\game-studio-kit\libraries\blender\studio-miniature-sculpt\src")
from studio_miniature_sculpt import (
    voxel_sculpt_part,
    build_heroic_miniature_head,
    build_collision_proxy,
    simulate_and_bake_cloth,
    shrinkwrap_gear_part,
    finish_hard_surface_part,
    bake_miniature_paint_job,
    make_miniature_material,
    make_flat_material,
    build_hem_uv_cloth_sheet,
    add_sculpted_hair_strand,
    add_anatomical_loft,
    render_miniature_turntable,
    push_clip_to_nla,
    author_humanoid_locomotion_clips,
)
```

## Locomotion Helpers (Stage 5)

- `author_humanoid_locomotion_clips(rig_pivots, preset="agile_rogue", fps=30)` authors two phase-locked 8-phase Richard Williams cycles:
  - `"walk"` (`32` frames / `1.067s` @ 30fps): upright relaxed stride with natural knee-pass clearance and delayed arm/elbow follow-through.
  - `"run"` (`24` frames / `0.80s` @ 30fps): forward sprint lean, bent-elbow arm pump, tucked recovery heel kick, and billowing cloak.
  - Built-in presets: `"agile_rogue"`, `"balanced_hero"`, `"heavy_knight"`, `"robed_caster"`.
  - Works on both 2-segment rigs (`left_knee`/`right_knee`/`left_elbow`/`right_elbow`) and 1-segment legacy rigs.
- `push_clip_to_nla(clip_name, pivots, base_loc, base_rot, keyframes)` writes explicit location & rotation keyframes to a fresh Action per pivot and pushes onto a shared-name NLA track so Blender's glTF exporter merges them into one named clip.

## Key Contract Notes

- **UV Ordering:** Assign UVs **before** `simulate_and_bake_cloth` (preserved through `CLOTH` + `SOLIDIFY`), and **after** `voxel_sculpt_part` (`REMESH` strips UVs).
- **glTF Export:** Wire `ShaderNodeVertexColor(layer_name="Color")` into `Principled BSDF Base Color` (already handled by `make_miniature_material` / `make_flat_material`). Export with `export_apply=False` so Empty animation pivots survive, and **`export_optimize_animation_size=False`** when exporting NLA animations so constant `BodyRoot.translation` channels are not stripped.
- **Godot 4.7 Pairing:** Use `LinearWithMipmaps`, `VertexColorUseAsAlbedo = true`, `VertexColorIsSrgb = false`, `DiffuseMode.Burley`, `SpecularMode.SchlickGgx`, and `RimEnabled = false` (prevents bright grazing rim halos on high-tri sculpts). Do **not** synthesize a `"RESET"` animation with unused limb `Position3D` tracks (Godot 4.7.2 `AnimationMixer` zeros them to `(0, 0, 0)` on clips that omit them); instead, store each pivot's `BasePos`/`BaseRot` on load, restore them right before `AnimationPlayer.Seek(t, true)`, and guard `BodyRoot.Position` against zeroing after `Seek`.
- **Verification:** Run `J:\Blender\blender.exe --background --python-exit-code 1 --python tests/smoke_test.py`.
