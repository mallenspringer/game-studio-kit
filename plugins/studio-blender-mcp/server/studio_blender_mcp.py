"""Zero-dependency Python 3 Stdio MCP server bridging Antigravity <-> Blender 5.2 worker.

Supports both:
  - Headless persistent Blender worker (lazy-started on first tool call, <1s warm latency)
  - Live GUI attach to the studio_blender_bridge addon inside an open Blender 5.2 window
"""

from __future__ import annotations

import atexit
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "studio-blender-mcp", "version": "0.1.0"}
WORKER_SCRIPT = Path(__file__).resolve().parent / "blender_worker.py"
DEFAULT_BLENDER_EXE = os.environ.get("STUDIO_BLENDER_EXE", r"J:\Blender\blender.exe")


def _log(msg: str) -> None:
    print(f"[studio-blender-mcp] {msg}", file=sys.stderr, flush=True)


class BlenderWorkerClient:
    def __init__(self) -> None:
        self.mode: str = "headless"
        self.host: str = "127.0.0.1"
        self.port: int = 0
        self.proc: subprocess.Popen[str] | None = None
        self.sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._buf = b""
        atexit.register(self.stop)

    def _is_connected(self) -> bool:
        return self.sock is not None

    def connect(self, mode: str = "headless", host: str = "127.0.0.1", port: int = 0, restart: bool = False) -> dict[str, Any]:
        with self._lock:
            if restart:
                self._close_locked()
            if self._is_connected() and self.mode == mode and (port == 0 or self.port == port):
                return {"status": "already_connected", "mode": self.mode, "host": self.host, "port": self.port}
            self._close_locked()

            if mode == "live":
                target_port = port or 9876
                s = socket.create_connection((host, target_port), timeout=5.0)
                s.settimeout(240.0)
                self.sock = s
                self.mode = "live"
                self.host = host
                self.port = target_port
                return {"status": "connected", "mode": "live", "host": host, "port": target_port}

            # Headless lazy worker
            blender_exe = DEFAULT_BLENDER_EXE
            if not Path(blender_exe).exists():
                raise FileNotFoundError(f"Blender executable not found: {blender_exe}. Set STUDIO_BLENDER_EXE.")
            cmd = [
                blender_exe,
                "--background",
                "--python-exit-code",
                "1",
                "--python",
                str(WORKER_SCRIPT),
                "--",
                "--host",
                host,
                "--port",
                str(port),
                "--mode",
                "headless",
            ]
            _log(f"Starting headless worker: {' '.join(cmd)}")
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self.proc = proc
            ready_port = 0
            deadline = time.time() + 30.0
            assert proc.stdout is not None
            while time.time() < deadline:
                if proc.poll() is not None:
                    err = proc.stderr.read() if proc.stderr else ""
                    raise RuntimeError(f"Blender worker exited prematurely ({proc.returncode}): {err[-1000:]}")
                line = proc.stdout.readline()
                if not line:
                    time.sleep(0.05)
                    continue
                m = re.search(r"STUDIO_BLENDER_WORKER_READY port=(\d+)", line)
                if m:
                    ready_port = int(m.group(1))
                    break
            if ready_port == 0:
                self._close_locked()
                raise TimeoutError("Timed out waiting for Blender worker readiness handshake.")

            # Drain remaining stdout/stderr in background so pipes never block
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    threading.Thread(target=lambda st=stream: [None for _ in st], daemon=True).start()

            s = socket.create_connection((host, ready_port), timeout=5.0)
            s.settimeout(240.0)
            self.sock = s
            self.mode = "headless"
            self.host = host
            self.port = ready_port
            return {"status": "connected", "mode": "headless", "host": host, "port": ready_port}

    def call(self, cmd: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            if not self._is_connected():
                self._lock.release()
                try:
                    self.connect(mode="headless")
                finally:
                    self._lock.acquire()
            assert self.sock is not None
            payload = (json.dumps({"cmd": cmd, "args": args or {}}) + "\n").encode("utf-8")
            self.sock.sendall(payload)
            while b"\n" not in self._buf:
                chunk = self.sock.recv(65536)
                if not chunk:
                    self._close_locked()
                    raise ConnectionError("Blender worker closed the connection.")
                self._buf += chunk
            line, self._buf = self._buf.split(b"\n", 1)
            return json.loads(line.decode("utf-8"))

    def _close_locked(self) -> None:
        if self.sock is not None:
            try:
                if self.mode == "headless":
                    self.sock.sendall((json.dumps({"cmd": "__shutdown__"}) + "\n").encode("utf-8"))
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        self._buf = b""
        if self.proc is not None:
            try:
                self.proc.wait(timeout=4.0)
            except Exception:
                try:
                    self.proc.terminate()
                except Exception:
                    pass
            self.proc = None

    def stop(self) -> dict[str, Any]:
        with self._lock:
            prev_mode = self.mode
            self._close_locked()
            return {"status": "stopped", "previous_mode": prev_mode}


WORKER = BlenderWorkerClient()

TOOLS: list[dict[str, Any]] = [
    {
        "name": "session_status",
        "description": "Report current Blender worker mode, port, Blender version, open .blend path, counts, and checkpoints.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "session_connect",
        "description": "Connect to a persistent headless Blender 5.2 worker or attach to an open live Blender GUI bridge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["headless", "live"], "default": "headless"},
                "host": {"type": "string", "default": "127.0.0.1"},
                "port": {"type": "integer", "default": 0},
                "restart": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "session_stop",
        "description": "Disconnect from live GUI bridge or shut down the headless Blender worker cleanly.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "scene_open",
        "description": "Open a .blend file or reset to an empty metric scene using BLENDER_EEVEE.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": ""},
                "reset_empty": {"type": "boolean", "default": False},
                "render_engine": {"type": "string", "default": "BLENDER_EEVEE"},
            },
        },
    },
    {
        "name": "scene_save",
        "description": "Save the current .blend file and/or create a named rollback checkpoint.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": ""},
                "checkpoint_name": {"type": "string", "default": ""},
            },
        },
    },
    {
        "name": "undo_checkpoint",
        "description": "Restore a previously saved named rollback checkpoint (or the latest checkpoint).",
        "inputSchema": {
            "type": "object",
            "properties": {"checkpoint_name": {"type": "string", "default": ""}},
        },
    },
    {
        "name": "scene_inspect",
        "description": "Return structured scene inventory: objects, world AABBs, poly/tri counts, UVs, modifiers, bones, actions, and extras.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_bones": {"type": "boolean", "default": True},
                "include_actions": {"type": "boolean", "default": True},
                "include_materials": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "run_blender_python",
        "description": "Execute targeted Python code inside the warm Blender 5.2 session and return result/stdout/stderr.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "default": ""},
                "script_path": {"type": "string", "default": ""},
                "args": {"type": "object", "default": {}},
            },
        },
    },
    {
        "name": "render_closeup",
        "description": "Render a raking-light close-up PNG of full, face, head, hair, neck, elbow, hips, hands, boots, cloak, or a named object/bone.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "region": {"type": "string", "default": "full"},
                "target": {"type": "string", "default": ""},
                "output_path": {"type": "string", "default": ""},
                "clay": {"type": "boolean", "default": True},
                "zone_id": {"type": "boolean", "default": False},
                "azimuth_deg": {"type": "number", "default": 24.0},
                "elevation_deg": {"type": "number", "default": 8.0},
                "resolution": {"type": "integer", "default": 640},
                "zoom_pad": {"type": "number", "default": 1.0},
            },
        },
    },
    {
        "name": "render_turntable",
        "description": "Render a horizontal turntable strip PNG (plus optional face close-up tile) in grey-resin clay, zone-id, or textured mode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "angles": {"type": "integer", "default": 4},
                "output_path": {"type": "string", "default": ""},
                "clay": {"type": "boolean", "default": True},
                "zone_id": {"type": "boolean", "default": False},
                "elevation_deg": {"type": "number", "default": 8.0},
                "tile_size": {"type": "integer", "default": 420},
                "include_face_closeup": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "render_anim_contact_sheet",
        "description": "Render a multi-row animation contact sheet PNG sampling frames across an Action.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action_name": {"type": "string", "default": ""},
                "frames": {"type": "integer", "default": 8},
                "output_path": {"type": "string", "default": ""},
                "clay": {"type": "boolean", "default": True},
                "zone_id": {"type": "boolean", "default": False},
                "camera_angles": {"type": "array", "items": {"type": "string"}, "default": ["side", "front_34"]},
                "tile_size": {"type": "integer", "default": 320},
            },
        },
    },
    {
        "name": "render_character_qa_dossier",
        "description": "Render 4 standardized character QA sheets (clay-vs-zone turnaround, 6-panel macro closeups, locomotion strip, and action strip with prop toggling).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_dir": {"type": "string", "default": ""},
                "tile_size": {"type": "integer", "default": 384},
                "samples": {"type": "integer", "default": 12},
                "idle_clip": {"type": "string", "default": "idle_short"},
                "locomotion_clips": {"type": "array", "items": {"type": "string"}, "default": ["idle_short", "walk", "run"]},
                "action_clips": {"type": "array", "items": {"type": "string"}, "default": ["idle_long", "battle_idle", "slash"]},
            },
        },
    },
    {
        "name": "check_clipping",
        "description": "Detect mesh-to-mesh intersections across animation frames via BVHTree.overlap (supports auto_pairs all-pairs matrix).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action_name": {"type": "string", "default": ""},
                "pairs": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}, "default": []},
                "auto_pairs": {"type": "boolean", "default": False},
                "ignore_pairs": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}, "default": []},
                "frame_step": {"type": "integer", "default": 1},
                "min_overlap_faces": {"type": "integer", "default": 2},
            },
        },
    },
    {
        "name": "inspect_foot_contact",
        "description": "Measure foot ground penetration, stance windows, and recommended exact kinematic stride length for Godot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action_name": {"type": "string", "default": ""},
                "left_foot_bone": {"type": "string", "default": "Foot.L"},
                "right_foot_bone": {"type": "string", "default": "Foot.R"},
                "ground_z": {"type": "number", "default": 0.0},
                "stance_tol_m": {"type": "number", "default": 0.045},
            },
        },
    },
    {
        "name": "inspect_weights",
        "description": "Validate Armature skin weights (unweighted verts, max influences <= 4, top bones).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mesh_name": {"type": "string", "default": ""},
                "max_influences": {"type": "integer", "default": 4},
            },
        },
    },
    {
        "name": "audit_character_rig",
        "description": "Audit heroic proportions, hand ratio, stance width, elbow weight band, sheath socket Z bounds, spine uprightness, idle foot stability, and belt/cape attachment gaps.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "export_godot_glb",
        "description": "Export unscaled unit-scale Godot 4.7 GLB with skins, animations, and glTF extras metadata.",
        "inputSchema": {
            "type": "object",
            "required": ["output_path"],
            "properties": {
                "output_path": {"type": "string"},
                "object_names": {"type": "array", "items": {"type": "string"}, "default": []},
                "require_unit_scale": {"type": "boolean", "default": True},
                "check_uv0": {"type": "boolean", "default": True},
                "extras": {"type": "object", "default": {}},
            },
        },
    },
]


def _handle_tool_call(name: str, args: dict[str, Any]) -> tuple[str, bool]:
    try:
        if name == "session_connect":
            data = WORKER.connect(
                mode=args.get("mode", "headless"),
                host=args.get("host", "127.0.0.1"),
                port=int(args.get("port", 0)),
                restart=bool(args.get("restart", False)),
            )
            return json.dumps(data, indent=2), False
        if name == "session_stop":
            return json.dumps(WORKER.stop(), indent=2), False
        if name == "session_status" and not WORKER._is_connected():
            return json.dumps({"connected": False, "mode": WORKER.mode, "blender_exe": DEFAULT_BLENDER_EXE}, indent=2), False

        resp = WORKER.call(name, args)
        if not resp.get("ok"):
            return json.dumps(resp, indent=2), True
        return json.dumps(resp.get("data", {}), indent=2), False
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)}, indent=2), True


def _read_message() -> tuple[dict[str, Any] | None, str]:
    """Read newline-delimited JSON-RPC (standard) or Content-Length framed message."""
    line = sys.stdin.buffer.readline()
    if not line:
        return None, "line"
    stripped = line.strip()
    if not stripped:
        return _read_message()
    if stripped.lower().startswith(b"content-length:"):
        length = int(stripped.split(b":", 1)[1].strip())
        while True:
            hdr = sys.stdin.buffer.readline()
            if not hdr or hdr in (b"\r\n", b"\n"):
                break
        body = sys.stdin.buffer.read(length)
        return json.loads(body.decode("utf-8")), "lsp"
    return json.loads(stripped.decode("utf-8")), "line"


def _write_message(msg: dict[str, Any], framing: str) -> None:
    raw = json.dumps(msg).encode("utf-8")
    if framing == "lsp":
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        sys.stdout.buffer.write(header + raw)
    else:
        sys.stdout.buffer.write(raw + b"\n")
    sys.stdout.buffer.flush()


def main() -> None:
    while True:
        req, framing = _read_message()
        if req is None:
            break
        method = req.get("method", "")
        msg_id = req.get("id")
        params = req.get("params") or {}

        if msg_id is None:
            # Notification (e.g., notifications/initialized)
            continue

        if method == "initialize":
            _write_message(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
                        "capabilities": {"tools": {}},
                        "serverInfo": SERVER_INFO,
                    },
                },
                framing,
            )
        elif method == "ping":
            _write_message({"jsonrpc": "2.0", "id": msg_id, "result": {}}, framing)
        elif method == "tools/list":
            _write_message({"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}, framing)
        elif method == "tools/call":
            tname = params.get("name", "")
            targs = params.get("arguments") or {}
            text, is_err = _handle_tool_call(tname, targs)
            _write_message(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"content": [{"type": "text", "text": text}], "isError": is_err},
                },
                framing,
            )
        else:
            _write_message(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                },
                framing,
            )
    WORKER.stop()


if __name__ == "__main__":
    main()
