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
)
```

## Key Contract Notes

- **UV Ordering:** Assign UVs **before** `simulate_and_bake_cloth` (preserved through `CLOTH` + `SOLIDIFY`), and **after** `voxel_sculpt_part` (`REMESH` strips UVs).
- **glTF Export:** Wire `ShaderNodeVertexColor(layer_name="Color")` into `Principled BSDF Base Color` (already handled by `make_miniature_material` / `make_flat_material`). Export with `export_apply=False` so Empty animation pivots survive.
- **Godot 4.7 Pairing:** Use `LinearWithMipmaps`, `VertexColorUseAsAlbedo = true`, `VertexColorIsSrgb = false`, `DiffuseMode.LambertWrap`, and subtle `RimEnabled = true` (`Rim = 0.22`).
- **Verification:** Run `J:\Blender\blender.exe --background --python-exit-code 1 --python tests/smoke_test.py`.
