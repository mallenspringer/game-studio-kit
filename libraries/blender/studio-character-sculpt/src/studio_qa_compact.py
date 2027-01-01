"""Compact headless Blender QA runner with hard pre-flight gates (Character Pipeline v3).

Usage:
    blender --background --python-exit-code 1 --python studio_qa_compact.py -- \
        --blend path/to/hero_v3.blend --out-dir path/to/qa_out \
        [--pairs A:B,C:D] [--clips idle_short,walk,run,slash,battle_idle,cast,idle_long] \
        [--fail-pairs A:B=0,C:D=100] [--render-dossier] [--frame-step 4]

Writes full JSON to `<out-dir>/qa_report.json` and emits a <=18-line summary
delimited by `=== COMPACT_QA_BEGIN ===` and `=== COMPACT_QA_END ===`.
Exits with code 2 when any hard pre-flight gate fails.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import bpy


def _parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="Compact Blender character QA runner")
    parser.add_argument("--blend", required=True, help="Path to character .blend file")
    parser.add_argument("--out-dir", required=True, help="Output directory for qa_report.json (and optional dossier)")
    parser.add_argument("--pairs", default="", help="Comma-separated MeshA:MeshB pairs for clipping checks")
    parser.add_argument(
        "--clips",
        default="idle_short,walk,run,slash,battle_idle,cast,idle_long",
        help="Comma-separated action names to check",
    )
    parser.add_argument("--fail-pairs", default="", help="Comma-separated MeshA:MeshB=max_overlap hard gates")
    parser.add_argument("--render-dossier", action="store_true", help="Also render 4-sheet Blender QA dossier")
    parser.add_argument("--frame-step", type=int, default=4, help="Frame step for clipping sweeps")
    return parser.parse_args(argv)


def _locate_mcp_server() -> Path:
    # studio-character-sculpt/src -> game-studio-kit/plugins/studio-blender-mcp/server
    kit_root = Path(__file__).resolve().parents[4]
    return kit_root / "plugins" / "studio-blender-mcp" / "server"


def _parse_pairs(raw: str) -> list[list[str]]:
    pairs: list[list[str]] = []
    for tok in raw.split(","):
        tok = tok.strip()
        if not tok or ":" not in tok:
            continue
        a, b = tok.split(":", 1)
        a, b = a.strip(), b.strip()
        if a and b:
            pairs.append([a, b])
    return pairs


def _parse_fail_pairs(raw: str) -> dict[tuple[str, str], int]:
    gates: dict[tuple[str, str], int] = {}
    for tok in raw.split(","):
        tok = tok.strip()
        if not tok or "=" not in tok or ":" not in tok:
            continue
        pair_s, max_s = tok.split("=", 1)
        a, b = pair_s.split(":", 1)
        try:
            gates[(a.strip(), b.strip())] = int(max_s.strip())
        except ValueError:
            continue
    return gates


def main() -> None:
    args = _parse_args()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    mcp_server = _locate_mcp_server()
    if str(mcp_server) not in sys.path:
        sys.path.insert(0, str(mcp_server))
    import blender_worker as bw  # type: ignore[import-not-found]

    blend_path = str(Path(args.blend).resolve())
    bpy.ops.wm.open_mainfile(filepath=blend_path)

    aud = bw.handle_audit_character_rig({})
    wgt = bw.handle_inspect_weights({"max_influences": 4})
    fc_w = bw.handle_inspect_foot_contact({"action_name": "walk"}) if "walk" in bpy.data.actions else None
    fc_r = bw.handle_inspect_foot_contact({"action_name": "run"}) if "run" in bpy.data.actions else None

    existing_objs = set(bpy.data.objects.keys())
    req_pairs = _parse_pairs(args.pairs)
    active_pairs = [[a, b] for a, b in req_pairs if a in existing_objs and b in existing_objs]
    skipped_pairs = [f"{a}:{b}" for a, b in req_pairs if not (a in existing_objs and b in existing_objs)]

    clips = [c.strip() for c in args.clips.split(",") if c.strip() and c.strip() in bpy.data.actions]
    clip_reports: dict[str, list[dict]] = {}
    pair_max: dict[tuple[str, str], int] = {(a, b): 0 for a, b in active_pairs}
    pair_detail: dict[tuple[str, str], list[str]] = {(a, b): [] for a, b in active_pairs}

    if active_pairs:
        for c in clips:
            res = bw.handle_check_clipping({"action_name": c, "pairs": active_pairs, "frame_step": args.frame_step})
            entries = []
            for p in res["pairs"]:
                key = (p["a"], p["b"])
                mx = int(p["max_overlap_pairs"])
                entries.append(
                    {
                        "pair": f"{p['a']} vs {p['b']}",
                        "a": p["a"],
                        "b": p["b"],
                        "passed": bool(p["passed"]),
                        "max": mx,
                        "frames": len(p["colliding_frames"]),
                    }
                )
                if mx > pair_max.get(key, 0):
                    pair_max[key] = mx
                if mx > 0:
                    pair_detail.setdefault(key, []).append(f"{c}={mx}")
            clip_reports[c] = entries

    dossier_status = "skipped"
    if args.render_dossier:
        dos = bw.handle_render_character_qa_dossier({"output_dir": str(out_dir), "tile_size": 320, "samples": 10})
        dossier_status = str(dos.get("status", "ok"))

    report = {
        "blend": blend_path,
        "audit": aud,
        "weights": wgt,
        "foot_walk": fc_w,
        "foot_run": fc_r,
        "clipping": clip_reports,
        "skipped_pairs": skipped_pairs,
        "dossier": dossier_status,
    }
    report_path = out_dir / "qa_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Evaluate hard pre-flight gates
    failures: list[str] = []
    if not wgt.get("passed", False):
        failures.append("WEIGHTS")
    if fc_w is not None and not fc_w.get("passed", False):
        failures.append(f"FOOT_WALK(pen={fc_w.get('max_floor_penetration_mm')}mm)")
    if fc_r is not None and not fc_r.get("passed", False):
        failures.append(f"FOOT_RUN(pen={fc_r.get('max_floor_penetration_mm')}mm)")

    fail_gates = _parse_fail_pairs(args.fail_pairs)
    for (a, b), max_allowed in fail_gates.items():
        if (a, b) not in pair_max:
            continue
        actual = pair_max[(a, b)]
        if actual > max_allowed:
            failures.append(f"{a}:{b}={actual}>{max_allowed}")

    # Compact <=18-line summary
    checks = aud.get("checks", {})
    failed_checks = [k for k, v in checks.items() if isinstance(v, bool) and not v]
    heads = aud.get("heads_tall", "?")
    lean_map = aud.get("spine_lean_deg", {})
    drift_map = aud.get("idle_foot_drift_m", {})
    lean_s = f"idle={lean_map.get('idle_short', '?')} walk={lean_map.get('walk', '?')}"
    drift_s = f"short={drift_map.get('idle_short', '?')} long={drift_map.get('idle_long', '?')}"
    aud_status = "ALL_PASS" if not failed_checks else f"FAIL({','.join(failed_checks)})"

    unw = sum(int(m.get("unweighted_verts", 0)) for m in wgt.get("meshes", []))
    ovr = sum(int(m.get("verts_over_limit", 0)) for m in wgt.get("meshes", []))
    wgt_line = f"WEIGHTS: {'PASS' if wgt.get('passed') else 'FAIL'} (unweighted={unw}, over4={ovr}, meshes={len(wgt.get('meshes', []))})"

    fw_s = f"pen={fc_w.get('max_floor_penetration_mm')}mm stride={fc_w.get('recommended_stride_extra')}" if fc_w else "n/a"
    fr_s = f"pen={fc_r.get('max_floor_penetration_mm')}mm stride={fc_r.get('recommended_stride_extra')}" if fc_r else "n/a"

    print("=== COMPACT_QA_BEGIN ===")
    print(f"RIG_AUDIT: {aud_status} | heads={heads} | lean_deg({lean_s}) | foot_drift_m({drift_s})")
    print(wgt_line)
    print(f"FEET: walk({fw_s}) | run({fr_s})")
    for a, b in active_pairs:
        mx = pair_max[(a, b)]
        det = ", ".join(pair_detail[(a, b)][:5]) if pair_detail[(a, b)] else "all_0"
        gate_s = f" [gate<={fail_gates[(a, b)]}]" if (a, b) in fail_gates else ""
        print(f"CLIP: {a} vs {b}: max={mx}{gate_s} ({det})")
    if skipped_pairs:
        print(f"SKIPPED_PAIRS: {','.join(skipped_pairs)}")
    print(f"DOSSIER: {dossier_status} | REPORT: {report_path}")
    print(f"PREFLIGHT: {'PASS' if not failures else 'FAIL (' + '; '.join(failures) + ')'}")
    print("=== COMPACT_QA_END ===")

    if failures:
        sys.exit(2)


if __name__ == "__main__":
    main()
