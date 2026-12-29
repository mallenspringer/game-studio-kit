---
name: blender-miniature-sculpt
description: >-
  Author high-craft, organic tabletop miniature 3D characters headlessly in Blender 5.2+
  using the studio-miniature-sculpt 4-stage pipeline (Voxel Remesh anatomy, headless
  frame_set cloth physics, Shrinkwrap conformal gear, and whole-character BVHTree
  oil-wash AO + 'Eavy Metal edge-highlight vertex painting). Use when building or
  refining 3D character/boss/NPC models for games instead of stacked primitive tubes.
---

# Blender Miniature Sculpt Workflow

Use `libraries/blender/studio-miniature-sculpt` whenever authoring 3D character models in Blender 5.2+ without GUI access.

## Anti-Doll Golden Rules

1. **Never stack raw cylinder/sphere tubes for anatomy.** Fuse overlapping anatomical volumes (ribcage, deltoids, pectorals, calves, jaw, brow, nose) using `voxel_sculpt_part(...)` so limbs and torsos flow organically.
2. **Use heroic miniature proportions (`4.6–5.0` heads tall) & subtle stance asymmetry.** Offset one foot forward, bend elbows `35°–48°`, add slight torso forward lean, and keep heads proportional with real brow/cheek/nose planes.
3. **Simulate soft cloth instead of rigging stiff ribbons.** Build a temporary voxel `COLLISION` mannequin via `build_collision_proxy`, drape hoods/cloaks/coat-tails/scarves with `simulate_and_bake_cloth` (`scene.frame_set` headlessly, no `VIEW_3D`), then delete the proxy before export.
4. **Conform armor/straps with `shrinkwrap_gear_part`.** Never guess belt/baldric/pauldron offsets by hand when `NEAREST_SURFACEPOINT` + `SOLIDIFY` + `BEVEL` hugs the sculpted anatomy cleanly.
5. **UV Ordering Matters:**
   - Assign **custom/hem UVs BEFORE `simulate_and_bake_cloth`** (preserved through `CLOTH` + `SOLIDIFY`).
   - Assign **box or face UVs AFTER `voxel_sculpt_part`** (`REMESH(VOXEL)` strips UVs).
6. **Whole-character `'Eavy Metal` paint pass last:** Call `bake_miniature_paint_job([root], ray_count=32)` once all parts are parented so contact AO casts dark cool shadows across hood brows, cloth pleats, and straps into `COLOR_0`.

## Verification Checklist

1. Export `.glb` with `export_apply=False` (preserves Empty animation pivots).
2. Audit the `.glb` JSON chunk: confirm `0` missing pivots, `100%` of primitives contain `COLOR_0`, and textured materials contain `baseColorTexture`.
3. Render & visually inspect **4 × `768×768` angles** (`front34`, `closeup`, `back34`, `side`) with `render_miniature_turntable` before scaling a style across a full roster.
4. In Godot 4.7, bypass stale `.glb.import` caches when overwriting `.glb` files and apply `LambertWrap` + subtle `RimEnabled = true` (`0.22`) for soft tabletop lighting.
