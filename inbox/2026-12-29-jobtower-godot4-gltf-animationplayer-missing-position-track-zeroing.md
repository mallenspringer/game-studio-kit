---
title: "Godot 4 glTF AnimationPlayer zeros omitted BodyRoot translation tracks without RESET"
date: "2026-12-29"
project: "JobTower"
kind: "gotcha"
engine: "godot"
engine_version: "4.7.2"
confidence: "verified"
tags: ["godot", "blender", "gltf", "animation", "animationplayer", "nla"]
related_paths: ["libraries/blender/studio-miniature-sculpt/AGENT_API.md"]
---

# Godot 4 glTF AnimationPlayer zeros omitted BodyRoot translation tracks without RESET

## Context
Exporting multi-clip articulated 3D character `.glb` models from Blender 5.2 LTS (`export_animation_mode="NLA_TRACKS"`) into Godot 4.7.2 and switching between clips that translate `BodyRoot` (`walk`, `run`, `slash`, `open_chest`) and clips that only rotate pivots (`idle_short`, `idle_long`, `battle_idle`, `talk`).

## Problem / Friction
When the character switched to `idle_short`, `BodyRoot.Position` collapsed from `(0.0, 0.84, 0.0)` to **`(0.0, 0.0, 0.0)`**, sinking the miniature waist-deep into the floor.

Two interacting defaults caused this:
1. Blender 5.2's glTF exporter defaults to `export_optimize_animation_size=True`, which strips constant `BodyRoot.translation` channels from clips where `BodyRoot` stays at its rest height.
2. Godot 4.7.2's `AnimationMixer` (`AnimationPlayer`) caches every track path referenced by *any* animation in the library. When switching to a clip that omits a cached track and no `"RESET"` animation exists, Godot resets that property to its type default (`Vector3.Zero`), overriding the node's initial scene transform.

## Verified Solution / Pattern
Synthesize a `"RESET"` animation on the Godot side — empirically, Blender 5.2's glTF exporter still strips constant `BodyRoot.translation` channels from idle clips even with `export_optimize_animation_size=False`, so **Godot runtime `"RESET"` synthesis is the reliable fix**:

1. **Godot 4.7 Runtime (`AnimationPlayer`):** On instantiation, if `!ap.HasAnimation("RESET")`, synthesize a `"RESET"` animation (`Length = 0.001f`) inside `ap.GetAnimationLibrary("")` containing `Position3D` and `Rotation3D` tracks at `t = 0` capturing every rig pivot's initial rest `Position` and `Quaternion`. (Verified empirically in Godot 4.7.2: `idle_short` `body.pos.y` jumped from `0.0` to `0.808` across `walk`/`run`/`idle_short` transitions!)
2. **Blender 5.2 Export Safety:** Pass `export_optimize_animation_size=False` when exporting NLA tracks and keyframe `location` + `rotation_euler` on every rig pivot in each clip.
3. **Defensive Grounding Guard:** After `ap.Seek(t, update: true)`, verify `BodyRoot.Position` hasn't collapsed to zero when `BodyBasePos.LengthSquared() > 0.01f`.

## Promotion Notes
- **Reusable across games?** Yes
- **Suggested target:** `reference/engines/godot/4.x/` (animation/glTF import gotchas) and `libraries/blender/studio-miniature-sculpt/AGENT_API.md` (already noted)
