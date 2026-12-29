---
title: "Articulated tabletop miniature 8-phase Walk/Run locomotion with distance-coupled phase"
date: "2026-12-29"
project: "JobTower"
kind: "pattern"
engine: "godot"
engine_version: "4.7.2"
confidence: "verified"
tags: ["animation", "locomotion", "blender", "godot", "analog-stick", "miniatures"]
related_paths: ["libraries/blender/studio-miniature-sculpt/AGENT_API.md"]
---

# Articulated tabletop miniature 8-phase Walk/Run locomotion with distance-coupled phase

## Context
Animating stylized tabletop miniature humanoid characters exported from headless Blender 5.2 LTS into Godot 4.7.2 with smooth analog-stick traversal (and keyboard WASD fallback) where both slow walking and athletic running must feel grounded, unhurried, and free of foot skating.

## Problem / Friction
Three issues make procedural or naive keyframed locomotion feel stiff and frantic:
1. Single-segment rigid legs and arms (no knee or elbow hinges) swing like peg limbs without passing-leg ground clearance or organic elbow lag.
2. Advancing a clip strictly by `dt * constant` decouples stride cadence from actual ground speed, creating frantic churning at slow speeds or wall-pushing.
3. Sharing one cycle for both walking and running lacks silhouette contrast between relaxed exploration and urgent sprinting.

## Verified Solution / Pattern
1. **2-Segment Articulated Pivot Hierarchy:** Split legs at `LeftKnee`/`RightKnee` and arms at `LeftElbow`/`RightElbow` (leaving child rest positions identical by subtracting the hinge offset from local mesh coordinates).
2. **Blender Z-up `-Y`-Facing Rotation Signs:**
   - `BodyRoot`: `+rx` = forward lean, `+rz` = torso yaw.
   - Hip / Shoulder (hanging `-Z`): **`-rx` = swing forward (`-Y`)**, `+rx` = swing backward (`+Y`).
   - Knee: **`+rx` = natural backward bend** (42° on walk passing, 76° tucked heel kick on run).
   - Elbow: **`-rx` = natural forward bend** (-10°..-20° relaxed walk, -44°..-64° bent sprint pump).
3. **Phase-Locked Richard Williams 8-Phase Cycles (`studio_miniature_sculpt.author_humanoid_locomotion_clips`):**
   - `walk`: 32 frames (`1.067s` @ 30fps, exact 4-frame phases), upright `~4.5°` lean, gentle weight-transfer bounce, `±20°` hip swing, relaxed trailing arms.
   - `run`: 24 frames (`0.80s` @ 30fps, exact 3-frame phases), `~18°` sprint lean, springy flight arc, `76°` recovery heel kick, bent-elbow arm pump, billowing cloak.
   - Built-in presets: `agile_rogue`, `balanced_hero`, `heavy_knight`, `robed_caster`.
4. **Distance-Coupled Phase & Analog Hysteresis in Godot:**
   - Maintain a single normalized `_gaitPhase ∈ [0, 1)` driven by `movedDist / strideTiles` (`WalkStrideTiles = 1.90f`, `RunStrideTiles = 2.65f`) so walk↔run transitions stay seamlessly phase-locked and foot cadence naturally matches speed (and stops when blocked by walls).
   - Add hysteresis around the analog pressure threshold (enter `run` at `>= 0.62`, return to `walk` at `<= 0.54`).
   - Map WASD/Arrows/D-Pad to full Run (`1.0`), with `Shift` modifier dropping digital speed to Walk (`0.42`).

## Promotion Notes
- **Reusable across games?** Yes
- **Suggested target:** `reference/patterns/` (character locomotion) and `libraries/blender/studio-miniature-sculpt/` (already implemented as Stage 5)
