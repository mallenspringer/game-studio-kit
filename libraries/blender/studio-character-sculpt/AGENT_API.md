---
library: "studio-character-sculpt"
engine: "Blender"
engine_version: "5.2+"
version: "0.1.0"
last_verified: "2026-12-31"
---

# Studio Character Sculpt — Agent Integration Guide

## Purpose
Reusable Blender 5.2+ sculpting & lookdev library providing:
1. **Geometry Nodes Sculpted Hair (`studio_hair_groom.py`)** — fluted multi-ridge miniature hair clumps projected cleanly onto the scalp dome with zero back-of-head bald patches, skinned 100% to `Head`.
2. **Conformal Sculpted Garments (`studio_garments.py`)** — body-shell extraction + raised folds/straps/bootlaces + lockstep `DATA_TRANSFER` weight transfer (`<= 4` influences/vert).
3. **Unified UV Packing & 1024px Normal/Cavity Bake (`studio_map_baker.py`)** — non-overlapping `TEXCOORD_0` paint atlas + Cycles Tangent-Space Normal + packed RGB Cavity/AO/Edge map embedded cleanly into glTF 2.0 `normalTexture` / `occlusionTexture`.

## Installation / Sync
Add `libraries/blender/studio-character-sculpt/src` (and `studio-character-rig/src`) to `sys.path`:
```python
from studio_hair_groom import groom_hair_preset
from studio_garments import (
    build_tunic_jerkin,
    build_trousers,
    build_laced_boots,
    build_bracers_and_gloves,
    build_belt_and_pouches,
    build_hood_cowl,
)
from studio_map_baker import pack_unified_paint_uvs, bake_character_detail_maps, apply_baked_maps_to_materials
```

## Public API
- `groom_hair_preset(body_obj, arm_obj, preset="rogue_swept"|"hooded_fringe"|"short_heroic")` -> `hair_obj`
- `build_tunic_jerkin`, `build_trousers`, `build_laced_boots`, `build_bracers_and_gloves`, `build_belt_and_pouches`, `build_hood_cowl` -> garment `bpy.types.Object`
- `pack_unified_paint_uvs(mesh_objects, weights=None, margin=0.012)`
- `bake_character_detail_maps(mesh_objects, out_dir, prefix="hero", resolution=1024, samples=8)` -> `(normal_img, cavity_img)`
- `apply_baked_maps_to_materials(mesh_objects, normal_img, cavity_img)`

## Invariants & Gotchas
- Uses Blender 5.2 verified Geometry Nodes sockets: `GeometryNodeResampleCurve.inputs["Mode"]` and `GeometryNodeCurveToMesh.inputs["Scale"]`.
- Bake with `CYCLES` (`device='CPU'`, `use_denoising=False`) and pack both PNGs into the `.blend` before glTF export.
- `glTF Material Output` node group's `Occlusion` socket exports RGB packed textures straight into Godot 4.7 `StandardMaterial3D.AOTexture`.

## Smoke Test
```powershell
& "J:\Blender\blender.exe" --background --python-exit-code 1 --python "C:\Users\Michael\Documents\00 - apps\game-studio-kit\libraries\blender\studio-character-sculpt\tests\build_and_verify_sculpt.py"
```
