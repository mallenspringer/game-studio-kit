"""Blender 5.2+ live GUI bridge extension for Studio Blender MCP."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import bpy


def _resolve_server_dir() -> Path:
    candidates = []
    env_dir = os.environ.get("STUDIO_BLENDER_MCP_SERVER_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(Path(r"C:\Users\Michael\Documents\00 - apps\game-studio-kit\plugins\studio-blender-mcp\server"))
    candidates.append(Path(__file__).resolve().parents[2] / "server")
    for c in candidates:
        if (c / "blender_worker.py").exists():
            return c
    raise RuntimeError(
        "Could not locate studio-blender-mcp/server/blender_worker.py. "
        "Set STUDIO_BLENDER_MCP_SERVER_DIR environment variable."
    )


def _import_worker():
    server_dir = str(_resolve_server_dir())
    if server_dir not in sys.path:
        sys.path.insert(0, server_dir)
    import blender_worker  # type: ignore[import-not-found]
    return blender_worker


class STUDIO_MCP_OT_start(bpy.types.Operator):
    bl_idname = "studio_mcp.start_bridge"
    bl_label = "Start Bridge"
    bl_description = "Start the localhost TCP bridge for Studio Blender MCP"

    def execute(self, context: bpy.types.Context):
        worker = _import_worker()
        port = int(context.scene.studio_mcp_port)
        bound = worker.start_live_bridge(host="127.0.0.1", port=port)
        context.scene.studio_mcp_port = bound
        self.report({"INFO"}, f"Studio Blender MCP Bridge listening on 127.0.0.1:{bound}")
        return {"FINISHED"}


class STUDIO_MCP_OT_stop(bpy.types.Operator):
    bl_idname = "studio_mcp.stop_bridge"
    bl_label = "Stop Bridge"
    bl_description = "Stop the localhost TCP bridge for Studio Blender MCP"

    def execute(self, context: bpy.types.Context):
        worker = _import_worker()
        worker.stop_live_bridge()
        self.report({"INFO"}, "Studio Blender MCP Bridge stopped")
        return {"FINISHED"}


class STUDIO_MCP_PT_panel(bpy.types.Panel):
    bl_label = "Studio MCP"
    bl_idname = "STUDIO_MCP_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Studio MCP"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        try:
            worker = _import_worker()
            running = bool(worker._LIVE_SERVER.get("running", False))
            active_port = worker._LIVE_SERVER.get("port", 9876)
        except Exception as exc:
            layout.label(text=f"Error: {exc}", icon="ERROR")
            return

        layout.prop(context.scene, "studio_mcp_port", text="Port")
        if running:
            layout.label(text=f"Listening on 127.0.0.1:{active_port}", icon="LINKED")
            layout.operator("studio_mcp.stop_bridge", icon="CANCEL")
        else:
            layout.label(text="Stopped", icon="UNLINKED")
            layout.operator("studio_mcp.start_bridge", icon="PLAY")


_CLASSES = (
    STUDIO_MCP_OT_start,
    STUDIO_MCP_OT_stop,
    STUDIO_MCP_PT_panel,
)


def register() -> None:
    bpy.types.Scene.studio_mcp_port = bpy.props.IntProperty(
        name="Studio MCP Port",
        default=9876,
        min=1024,
        max=65535,
    )
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    try:
        _import_worker().stop_live_bridge()
    except Exception:
        pass
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    if hasattr(bpy.types.Scene, "studio_mcp_port"):
        del bpy.types.Scene.studio_mcp_port
