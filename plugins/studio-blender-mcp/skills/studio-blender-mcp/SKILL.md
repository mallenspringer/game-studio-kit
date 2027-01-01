---
name: studio-blender-mcp
description: Use the Studio Blender MCP server (studio-blender) for fast iterative Blender 5.2 character sculpting, visual close-up/turntable/contact-sheet critique, automated BVHTree clipping QA, foot-contact/stride measurement, weight inspection, and unscaled Godot 4.7 GLB export.
---

# Studio Blender MCP Workflow

Prefer the `studio-blender` MCP tools over cold-booting headless Blender CLI scripts when iterating on characters, hair, garments, rigs, or animations.

## Standard Visual-Critique & QA Loop
1. **Open / Inspect:** Call `scene_open(path=...)` and `scene_inspect()` to confirm exact object names, world height, UV layers, armature bones, and Actions.
2. **Checkpoint Before Risky Edits:** Call `scene_save(checkpoint_name="before_sculpt")` so `undo_checkpoint()` can roll back instantly.
3. **Iterate Quickly:** Use `run_blender_python(code=...)` (returning a JSON-serializable `result` dict) inside the warm persistent Blender process (`< 1s`).
4. **Visually Critique:**
   - Call `render_turntable(clay=True, include_face_closeup=True)` to inspect overall heroic silhouette and facial planes.
   - Call `render_turntable(zone_id=True, include_face_closeup=True)` for high-contrast Zone-ID colors where any clipping between armor, capelet, boots, or skin is immediately unmistakable.
   - Call `render_closeup(region="face"|"hair"|"neck"|"elbow"|"hips"|"hands"|"boots"|"cloak", clay=True, zone_id=False|True)` for tight raking-light inspection.
   - Inspect every rendered PNG with `read_file`.
5. **Run Mandatory Animation QA Gates Before Export:**
   - `audit_character_rig()` — enforce heroic `heads_tall` (`5.6..7.4`), `hand_to_head_ratio <= 1.08`, `stance_ratio <= 0.65`, `elbow_weight_band_m <= 0.11`, and sheath socket Z bounds (`0.42..0.72`).
   - `inspect_weights(max_influences=4)` — confirm zero unweighted vertices and <= 4 influences/vertex.
   - `check_clipping(action_name=..., auto_pairs=True, ignore_pairs=[...])` — run an automatic all-pairs `BVHTree.overlap` matrix across keyframes.
   - `inspect_foot_contact(action_name=...)` — verify stance foot slip `<= 15 mm` and floor penetration, and copy `recommended_stride_extra` into Armature custom properties (`studio_stride_<clip>`).
   - `render_anim_contact_sheet(action_name=..., frames=8, zone_id=True)` — visually verify gait, silhouette, and garment clearance.
6. **Export:** Call `export_godot_glb(output_path=..., require_unit_scale=True, check_uv0=True)` so Godot 4.7 `SpringBoneSimulator3D` receives an unscaled `1.0` rig with embedded stride metadata.

## Reproducibility Rule
When a character reaches approval, save both the finalized `.blend` source file (`scene_save(path=...)`) and a concise parameter/recipe script so the asset remains reproducible.

## Live GUI Mode
If the user has Blender open with the **Studio MCP** addon started (`127.0.0.1:9876`), call `session_connect(mode="live", host="127.0.0.1", port=9876)`. Calling `session_stop()` in live mode only disconnects and never closes the user's Blender window.
