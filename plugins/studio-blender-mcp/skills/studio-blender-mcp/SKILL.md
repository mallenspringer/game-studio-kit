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
4. **Visually Critique (Standardized 4-Sheet QA Dossier):**
   - Call `render_character_qa_dossier(output_dir=...)` to generate all 4 standardized sheets in one call:
     - `01_turnaround_clay_vs_zone.png` — 4-angle clay turnaround above 4-angle `zone_id=True` turnaround, forced to `idle_short` frame 1 (sheathed).
     - `02_closeups_6panel.png` — 2×3 `zone_id=True` macro grid (face front, neck/cape-seam side, rear hood & cape seam, hips/belt/baldric/sheaths, `battle_idle` hands gripping weapons, boots/laces).
     - `03_locomotion.png` — Front + side strips for `idle_short`, `walk`, and `run` (sheathed).
     - `04_actions.png` — Front-3/4 + side strips for `idle_long` (whetstone + right dagger), `battle_idle`, and `slash` (dual weapons).
   - For targeted follow-ups, use `render_turntable(...)` or `render_closeup(region="face"|"hair"|"neck"|"elbow"|"hips"|"hands"|"boots"|"cloak", clay=True, zone_id=False|True)`.
   - Inspect **every** rendered PNG with `read_file` against the character's orthographic reference sheet.
5. **Run Mandatory Animation QA Gates Before Export:**
   - `audit_character_rig()` — enforce heroic `heads_tall` (`5.6..7.4`), `hand_to_head_ratio <= 1.08`, `stance_ratio <= 0.65`, `elbow_weight_band_m <= 0.11`, sheath socket Z bounds (`0.42..0.72`), `spine_lean_deg` (`idle_short <= 8°`, `walk <= 12°`), `idle_foot_drift_m` (`idle_short`/`idle_long <= 0.03m`), and `garment_attachment_gap_m` (`belt_inner_gap_m <= 0.03m`, `cape_top_gap_m <= 0.035m`).
   - `inspect_weights(max_influences=4)` — confirm zero unweighted vertices and <= 4 influences/vertex.
   - `check_clipping(action_name=..., auto_pairs=True, ignore_pairs=[...])` — run an automatic all-pairs `BVHTree.overlap` matrix across keyframes.
   - `inspect_foot_contact(action_name=...)` — verify stance foot slip `<= 15 mm` and floor penetration, and copy `recommended_stride_extra` into Armature custom properties (`studio_stride_<clip>`).
   - `render_anim_contact_sheet(action_name=..., frames=8, zone_id=True)` — visually verify gait, silhouette, and garment clearance when spot-checking a single clip.
6. **Multi-Pass Visual Rubric & No Unverified Edits Rule:**
   - Perform **2–3 critique-and-fix passes** inspecting all 4 dossier sheets via `read_file` alongside the orthographic reference before hand-off.
   - **Never** make geometry, weight, or animation edits after the final QA dossier without re-rendering and re-inspecting all affected sheets.
7. **Export:** Call `export_godot_glb(output_path=..., require_unit_scale=True, check_uv0=True)` so Godot 4.7 `SpringBoneSimulator3D` receives an unscaled `1.0` rig with embedded stride metadata.

## Reproducibility Rule
When a character reaches approval, save both the finalized `.blend` source file (`scene_save(path=...)`) and a concise parameter/recipe script so the asset remains reproducible.

## Live GUI Mode
If the user has Blender open with the **Studio MCP** addon started (`127.0.0.1:9876`), call `session_connect(mode="live", host="127.0.0.1", port=9876)`. Calling `session_stop()` in live mode only disconnects and never closes the user's Blender window.
