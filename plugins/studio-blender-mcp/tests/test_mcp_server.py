"""End-to-end automated Stdio MCP JSON-RPC 2.0 test suite for studio-blender-mcp."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PLUGIN_DIR.parents[1]
SERVER_SCRIPT = PLUGIN_DIR / "server" / "studio_blender_mcp.py"
SPIKE03_BLEND = REPO_ROOT / "assets" / "character_kit" / "rd_spikes" / "out" / "spike03_rigged_cape.blend"
OUT_DIR = REPO_ROOT / "assets" / "character_kit" / "rd_spikes" / "out" / "mcp_test"


class McpClient:
    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER_SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def send(self, method: str, params: dict | None = None, notify: bool = False) -> dict | None:
        msg: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self._id += 1
            msg["id"] = self._id
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        if notify:
            return None
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"MCP server exited early. stderr={err[-1500:]}")
        return json.loads(line)

    def call_tool(self, name: str, args: dict | None = None) -> tuple[dict, bool]:
        resp = self.send("tools/call", {"name": name, "arguments": args or {}})
        assert resp is not None and "result" in resp, f"Bad response for {name}: {resp}"
        res = resp["result"]
        is_err = bool(res.get("isError", False))
        text = res["content"][0]["text"]
        return json.loads(text), is_err

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=10)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    assert SPIKE03_BLEND.exists(), f"Missing Spike 3 blend: {SPIKE03_BLEND}"

    client = McpClient()
    try:
        init = client.send("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}})
        assert init and init["result"]["serverInfo"]["name"] == "studio-blender-mcp"
        client.send("notifications/initialized", {}, notify=True)

        ping = client.send("ping")
        assert ping and "result" in ping

        tools_resp = client.send("tools/list")
        assert tools_resp is not None
        tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
        assert len(tool_names) == 17, f"Expected 17 tools, got {len(tool_names)}: {tool_names}"
        assert "render_character_qa_dossier" in tool_names, f"Missing render_character_qa_dossier in {tool_names}"
        print(f"[PASS] tools/list -> {len(tool_names)} tools")

        conn, err = client.call_tool("session_connect", {"mode": "headless"})
        assert not err and conn["status"] == "connected", conn
        print(f"[PASS] session_connect -> port {conn['port']}")

        st, err = client.call_tool("session_status")
        assert not err and "5.2" in st["blender_version"], st
        print(f"[PASS] session_status -> {st['blender_version']}")

        op, err = client.call_tool("scene_open", {"path": str(SPIKE03_BLEND)})
        assert not err and op["object_count"] >= 4, op
        print(f"[PASS] scene_open -> {op['object_count']} objects")

        insp, err = client.call_tool("scene_inspect")
        assert not err and len(insp["actions"]) >= 1, insp
        print(f"[PASS] scene_inspect -> actions={[a['name'] for a in insp['actions']]}")

        py_res, err = client.call_tool("run_blender_python", {"code": "result = {'arm_names': [o.name for o in bpy.data.objects if o.type == 'ARMATURE']}"})
        assert not err and "StudioHumanoidRig" in py_res["result"]["arm_names"], py_res
        print(f"[PASS] run_blender_python -> {py_res['result']}")

        cp, err = client.call_tool("scene_save", {"checkpoint_name": "test_cp"})
        assert not err and "test_cp" in cp["checkpoints"], cp
        rest, err = client.call_tool("undo_checkpoint", {"checkpoint_name": "test_cp"})
        assert not err and rest["restored_checkpoint"] == "test_cp", rest
        print("[PASS] scene_save + undo_checkpoint")

        closeup_p = OUT_DIR / "mcp_face_closeup.png"
        cu, err = client.call_tool("render_closeup", {"region": "face", "clay": True, "resolution": 448, "output_path": str(closeup_p)})
        assert not err and closeup_p.exists() and closeup_p.stat().st_size > 1000, cu
        print(f"[PASS] render_closeup -> {closeup_p.name} ({closeup_p.stat().st_size} bytes)")

        zid_p = OUT_DIR / "mcp_zone_id_closeup.png"
        zi, err = client.call_tool("render_closeup", {"region": "full", "zone_id": True, "resolution": 448, "output_path": str(zid_p)})
        assert not err and zid_p.exists() and zid_p.stat().st_size > 1000, zi
        print(f"[PASS] render_closeup(zone_id=True) -> {zid_p.name} ({zid_p.stat().st_size} bytes)")

        tt_p = OUT_DIR / "mcp_turntable.png"
        tt, err = client.call_tool("render_turntable", {"angles": 4, "include_face_closeup": True, "tile_size": 320, "clay": True, "output_path": str(tt_p)})
        assert not err and tt_p.exists() and tt_p.stat().st_size > 1000, tt
        print(f"[PASS] render_turntable -> {tt_p.name} ({tt_p.stat().st_size} bytes)")

        cs_p = OUT_DIR / "mcp_walk_sheet.png"
        cs, err = client.call_tool("render_anim_contact_sheet", {"action_name": "walk", "frames": 6, "camera_angles": ["side", "front_34"], "tile_size": 256, "clay": True, "output_path": str(cs_p)})
        assert not err and cs_p.exists() and cs_p.stat().st_size > 1000, cs
        print(f"[PASS] render_anim_contact_sheet -> {cs_p.name} ({cs_p.stat().st_size} bytes)")

        clip, err = client.call_tool("check_clipping", {"action_name": "walk", "auto_pairs": True, "frame_step": 6})
        assert not err and "pairs" in clip and len(clip["pairs"]) >= 1, clip
        print(f"[PASS] check_clipping(auto_pairs=True) -> passed={clip['passed']}, pairs={len(clip['pairs'])}")

        aud, err = client.call_tool("audit_character_rig")
        assert not err and "heads_tall" in aud and "stance_ratio" in aud, aud
        for key in ("spine_lean_deg", "idle_foot_drift_m", "garment_attachment_gap_m", "spine_lean_ok", "idle_foot_ok", "garment_gap_ok"):
            assert key in aud, f"Missing {key} in audit_character_rig output: {aud}"
        print(
            f"[PASS] audit_character_rig -> passed={aud['passed']}, heads={aud['heads_tall']}, "
            f"hand={aud['hand_to_head_ratio']}, stance={aud['stance_ratio']}, "
            f"lean={aud['spine_lean_deg']}, foot_drift={aud['idle_foot_drift_m']}, "
            f"gaps={aud['garment_attachment_gap_m']}, issues={aud['issues']}"
        )

        dossier_dir = OUT_DIR / "dossier"
        dos, err = client.call_tool("render_character_qa_dossier", {"output_dir": str(dossier_dir), "tile_size": 220, "samples": 8})
        assert not err and dos.get("status") == "ok", dos
        for sheet_name in ("01_turnaround_clay_vs_zone.png", "02_closeups_6panel.png", "03_locomotion.png", "04_actions.png"):
            sp = dossier_dir / sheet_name
            assert sp.exists() and sp.stat().st_size > 1000, f"Missing or empty dossier sheet: {sp}"
        print(f"[PASS] render_character_qa_dossier -> 4 sheets in {dossier_dir.name}")

        fc, err = client.call_tool("inspect_foot_contact", {"action_name": "walk"})
        assert not err and fc["recommended_stride_extra"] > 0.1, fc
        print(f"[PASS] inspect_foot_contact -> stride={fc['recommended_stride_extra']}m, pen={fc['max_floor_penetration_mm']}mm, passed={fc['passed']}")

        wt, err = client.call_tool("inspect_weights", {"max_influences": 4})
        assert not err and wt["meshes"], wt
        print(f"[PASS] inspect_weights -> passed={wt['passed']}, meshes={[m['mesh'] for m in wt['meshes']]}")

        glb_p = OUT_DIR / "mcp_export_test.glb"
        ex, err = client.call_tool("export_godot_glb", {"output_path": str(glb_p), "require_unit_scale": True, "check_uv0": True})
        assert not err and glb_p.exists() and glb_p.stat().st_size > 10000, ex
        print(f"[PASS] export_godot_glb -> {glb_p.name} ({ex['bytes']} bytes)")

        stop, err = client.call_tool("session_stop")
        assert not err and stop["status"] == "stopped", stop
        print("[PASS] session_stop")
        print("STUDIO_BLENDER_MCP_ALL_TESTS_PASSED")
    finally:
        client.close()


if __name__ == "__main__":
    main()
