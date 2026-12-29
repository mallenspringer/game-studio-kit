---
title: "Blender 5.2 headless miniature pipeline: Cloth via frame_set, UV order, glTF COLOR_0 & Godot import freshness"
date: "2026-12-29"
project: "JobTower"
kind: "pattern"
engine: "godot"
engine_version: "4.7.2"
confidence: "verified"
tags: ["blender-5.2", "headless", "cloth", "voxel-remesh", "gltf", "vertex-color", "godot-import"]
related_paths: ["reference/engines/godot/4.7-rendering-and-shaders.md"]
---

# Blender 5.2 headless miniature pipeline: Cloth via frame_set, UV order, glTF COLOR_0 & Godot import freshness

## Context
Automating multi-part articulated `.glb` tabletop miniature characters in headless Blender `5.2.3 LTS` (`--background --python-exit-code 1`) and hot-loading updated `.glb` files in Godot `4.7.2 .NET`.

## Problem / Friction
1. `bpy.ops.ptcache.bake` relies on UI/area context overrides in headless mode.
2. `REMESH(VOXEL)` destroys pre-existing UV layers, whereas `CLOTH` + `SOLIDIFY` preserves them.
3. Blender 5.2 `io_scene_gltf2` may omit `COLOR_0` unless vertex color is explicitly wired through `ShaderNodeVertexColor(layer_name="Color")` on a `CORNER` `BYTE_COLOR` attribute.
4. Godot keeps returning stale `.godot/imported/*.scn` meshes via `ResourceLoader.Load<PackedScene>` after overwriting an exported `.glb` on disk until the editor re-imports it.
5. `numpy` uint32 hashing throws `OverflowError: Python int too large to convert to C long` unless masked (`& 0xFFFFFFFF`) before `np.uint32(...)`.

## Verified Solution / Pattern
1. Step headless `CLOTH` + `COLLISION` + `WIND` physics by calling `scene.frame_set(f)` for `f in range(1, frames + 1)`, capture `depsgraph.evaluated_get()`, transform world-space draped vertices back by `parent.matrix_world.inverted_safe()`, then apply `SOLIDIFY` + `SUBSURF`.
2. Assign hem-aligned UVs **before** `CLOTH` simulation, and assign box/front-face UVs **after** `VOXEL REMESH` + `SMOOTH` + `DECIMATE`.
3. Wire `ShaderNodeVertexColor(layer_name="Color")` multiplied into `Principled BSDF Base Color` (verified `43/43` primitives exported `COLOR_0` alongside `baseColorTexture` in `job_thief.glb`).
4. In Godot `Hd2dModelLibrary`, check `File.GetLastWriteTimeUtc(glbPath) <= File.GetLastWriteTimeUtc(glbPath + ".import")`; when stale, fall back to direct `GltfDocument.AppendFromFile`. Enable `DiffuseMode.LambertWrap` + subtle `RimEnabled = true` (`Rim = 0.22f`) for soft tabletop lighting on painted miniatures.

## Promotion Notes
- **Reusable across games?** Yes.
- **Suggested target:** Promote into `reference/engines/godot/4.7-rendering-and-shaders.md` or a new `reference/patterns/blender-5.2-headless-miniatures.md` note.
