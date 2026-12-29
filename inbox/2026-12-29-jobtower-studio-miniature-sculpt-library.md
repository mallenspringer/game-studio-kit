---
title: "Library candidate: studio-miniature-sculpt for headless Blender 5.2+ tabletop miniatures"
date: "2026-12-29"
project: "JobTower"
kind: "library-candidate"
engine: "godot"
engine_version: "4.7.2"
confidence: "verified"
tags: ["blender", "gltf", "miniatures", "voxel-remesh", "cloth-sim", "shrinkwrap", "bvh-ao", "godot"]
related_paths: ["libraries/blender/studio-miniature-sculpt/AGENT_API.md", "plugins/game-studio-kit/skills/blender-miniature-sculpt/SKILL.md"]
---

# Library candidate: studio-miniature-sculpt for headless Blender 5.2+ tabletop miniatures

## Context
Building organic, detailed ~4.8-head heroic tabletop miniature characters (`job_thief`) headlessly via **Blender 5.2.3 LTS** (`J:\Blender\blender.exe`) for Godot 4.7's `models3d` ("3D Miniatures") aesthetic style.

## Problem / Friction
Pure `bmesh` stacked-tube/sphere rigs with uniform procedural micro-bump noise inevitably look like rigid clay/Playmobil dolls. Rebuilding sculpting, cloth draping, armor fitting, and paint shading ad hoc per game project wastes effort and repeats headless Blender pitfalls.

## Verified Solution / Pattern
Created a reusable library and companion skill in `game-studio-kit`:
- Library: `libraries/blender/studio-miniature-sculpt/` (`src/studio_miniature_sculpt.py`, `AGENT_API.md`, `tests/smoke_test.py`)
- Skill: `plugins/game-studio-kit/skills/blender-miniature-sculpt/SKILL.md`

It implements a 4-stage headless pipeline verified end-to-end with `STUDIO_MINIATURE_SCULPT_SMOKE_TEST_PASSED`:
1. `voxel_sculpt_part` / `build_heroic_miniature_head` (`REMESH(VOXEL)` -> `SMOOTH` -> `DECIMATE` -> post-remesh UVs)
2. `build_collision_proxy` + `simulate_and_bake_cloth` (real headless `CLOTH` + `COLLISION` + `WIND` via `scene.frame_set(f)`)
3. `shrinkwrap_gear_part` (`NEAREST_SURFACEPOINT`, `OUTSIDE_SURFACE`, `SOLIDIFY`, `BEVEL`)
4. `bake_miniature_paint_job` (whole-character 32-ray `BVHTree` oil-wash AO + discrete convex `'Eavy Metal` edge highlights + zenithal hue ramp -> `BYTE_COLOR` corner attribute `"Color"` / glTF `COLOR_0`)

## Promotion Notes
- **Reusable across games?** Yes — any 2.5D/3D Godot, Unity, or Unreal project generating stylized characters, bosses, or props headlessly in Blender 5.2+.
- **Suggested target:** Add `studio-miniature-sculpt` and `blender-miniature-sculpt` entries to `CATALOG.md` during next `curate-studio-kit` pass.
