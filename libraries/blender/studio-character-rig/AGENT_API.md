---
library: "studio-character-rig"
engine: "Blender"
engine_version: "5.2+"
version: "0.1.0"
last_verified: "2026-12-31"
---

# Studio Character Rig — Agent Integration Guide

## Purpose
Reusable Blender 5.2+ humanoid armature (`SkeletonProfileHumanoid`-compatible + 3×4 cape bone grid), conformal anti-clipping cape skinning, character-space pose helper, analytical 2-bone leg IK solver, and 9 shared locomotion/interaction clips exported at unscaled `1.0` world height for Godot 4.7 `Skeleton3D` + `SpringBoneSimulator3D`.

## Installation / Sync
Add `libraries/blender/studio-character-rig/src` to `sys.path` inside Blender Python scripts:
```python
from studio_humanoid_rig import (
    STUDIO_HERO_HEIGHT_M,
    rescale_mesh_to_height,
    build_studio_humanoid_armature,
    build_and_skin_cape,
    skin_body_and_eyes,
    set_pose_world_euler,
)
from studio_locomotion import author_shared_clips
```

## Public API
- `STUDIO_HERO_HEIGHT_M = 1.52` — canonical unscaled Godot world height (`min_z == 0.0`).
- `rescale_mesh_to_height(body_obj, eyes_obj=None, target_height=1.52)` — normalizes vertices and applies `scale == (1,1,1)`.
- `build_studio_humanoid_armature(body_obj, name="StudioHumanoidRig")` -> `(arm_obj, landmarks)` — builds the 39-bone rig from MPFB2 `joint-*` centroids with deterministic rolls and `QUATERNION` pose mode.
- `build_and_skin_cape(arm_obj, body_obj, landmarks, min_clearance_m=0.024)` -> `cape_obj` — generates a `12×12` quad cape with UV0 and outward clearance pushed away from the body mesh, skinned across `Cape_{L,C,R}_01..04` + `UpperChest`.
- `skin_body_and_eyes(body_obj, eyes_obj, arm_obj, max_influences=4)` — skins body with `ARMATURE_AUTO` (excluding cape/socket bones), limits & normalizes weights, fills any unweighted verts, ensures UV0, and parents eyes rigidly to `Head`.
- `author_shared_clips(arm_obj)` -> `dict[str, float]` — authors 9 shared NLA-pushed Actions (`idle_short`, `walk`, `run`, `battle_idle`, `slash`, `interact`, `open_chest`, `talk`, `hit`) and writes `studio_rig_version`, `studio_target_height_m`, `studio_stride_walk`, and `studio_stride_run` custom properties onto `arm_obj`.

## Invariants & Gotchas
- Export glTF with `export_apply=False`, `export_skins=True`, `export_extras=True`, `export_animations=True`, `export_yup=True` — **never** rescale the armature in Godot (`SpringBoneSimulator3D` requires `scale == Vector3.ONE` on the entire ancestor chain).
- All pose animations use `set_pose_world_euler(...)` to convert character-space rotations (`X` pitch, `Y` roll/abduction, `Z` yaw) into exact bone-local quaternions.

## v3 Native MPFB2 Rig & CC0 Mocap Retargeter (Recommended)
Prefer `studio_mpfb_rig.py` + `studio_mocap_retarget.py` over v2 `ARMATURE_AUTO` / procedural sine locomotion:
```python
from studio_mpfb_rig import STUDIO_HERO_HEIGHT_M, create_mpfb_heroic_rigged_base
from studio_mocap_retarget import retarget_quaternius_clips

body, eyes, arm_obj = create_mpfb_heroic_rigged_base(
    gender=0.72, age=0.46, muscle=0.62, weight=0.40,
    head_scale=1.03, hand_scale=1.00, foot_scale=1.00,
    target_height=STUDIO_HERO_HEIGHT_M,
)
strides = retarget_quaternius_clips(arm_obj)
```
- Preserves MPFB2's artist-painted `game_engine` weights (crisp elbows `~0.067–0.103 m`, zero rubber-band distortion), strips non-deform symmetry groups (`Left`/`Right`), keeps all 30 finger bones, adds `Cape_{L,C,R}_01..04`, and tail-anchors `WeaponSocket.L/.R` (palm center) & `SheathSocket.L/.R` (outer hip/belt).
- Retargets 11 CC0 clips from `assets/character_kit/mocap/quaternius_ual/AnimationLibrary_Godot_Standard.gltf` (`idle_short`, `walk`, `run`, `battle_idle`, `slash`, `interact`, `open_chest`, `talk`, `hit`, `death`, `cast`) using top-down world-quaternion rest-direction alignment (automatically adducts wide A-pose legs inward, grounds feet to `Z=0.0`).

## Smoke Test
```powershell
& "J:\Blender\blender.exe" --background --python-exit-code 1 --python "C:\Users\Michael\Documents\00 - apps\game-studio-kit\libraries\blender\studio-character-rig\tests\build_and_verify_rig_v3.py"
```
Then run `studio-blender-mcp` QA tools (`audit_character_rig`, `inspect_weights`, `check_clipping(auto_pairs=True)`, `inspect_foot_contact`, `render_turntable`, `render_anim_contact_sheet`) on `tests/out/rig_v3_bare_verify.blend`.
