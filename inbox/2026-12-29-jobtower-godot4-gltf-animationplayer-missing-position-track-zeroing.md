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
**Warning — do NOT add unused `Position3D` tracks to a synthesized `"RESET"` animation!** In Godot 4.7.2, `AnimationPlayer.Seek(t, true)` does **not** fall back to `"RESET"` tracks for properties missing from the active clip; instead, adding `Position3D` tracks for static limbs (`LeftArm`, `RightArm`, `LeftLeg`, `RightLeg`, `HeadPart`) into `"RESET"` registers those paths in `AnimationMixer`'s cache with default **`Vector3.Zero`**, which **collapses every shoulder, head, and leg to `(0, 0, 0)`** on clips that only rotate them!

The verified bulletproof fix is **two clean rules**:
1. **Blender NLA Authoring (`push_clip_to_nla`):** Set `track.mute = True` immediately after creating each NLA track AND restore every pivot's `location = base_loc[p].copy()` and `rotation_euler = base_rot[p]`. Otherwise, Blender's depsgraph evaluates unmuted tracks when `ad.action = None`, bleeding the previous clip (e.g., `run`'s crouch and `40°` arm swing) into subsequent clips and the exported GLB rest pose. Blender 5.2's `export_animation_mode="NLA_TRACKS"` still exports muted tracks cleanly.
2. **Godot 4.7 Runtime (`TrySampleAnim`):** Record every pivot's initial rest `BasePos` and `BaseRot` on load (do **not** synthesize `"RESET"` with limb `Position3D` tracks). Immediately before calling `ap.Seek(t, update: true)`, reset every pivot to `(BasePos, BaseRot)` so omitted tracks never keep stale poses. Right after `Seek`, guard `BodyRoot.Position` against `(0, 0, 0)` zeroing (`if (BodyRoot.Position.LengthSquared() < 0.001f) BodyRoot.Position = BodyBasePos;`) and keep static limb pivots at their exact `BasePos`.

## Promotion Notes
- **Reusable across games?** Yes
- **Suggested target:** `reference/engines/godot/4.x/` (animation/glTF import gotchas) and `libraries/blender/studio-miniature-sculpt/AGENT_API.md` (already noted)
