# Studio Blender MCP (`studio-blender-mcp`)

Zero-dependency Python 3 Stdio MCP server + persistent Blender 5.2 LTS worker daemon built for **visual critique**, **automated clipping QA**, **foot-contact / stride measurement**, and **Godot 4.7 glTF export**.

## Modes
- **Headless Worker (default):** Lazily spawns `J:\Blender\blender.exe --background --python-exit-code 1` on localhost TCP and keeps it warm across tool calls (`< 1s` iteration). Terminated cleanly on `session_stop` or stdin EOF.
- **Live GUI Bridge:** Install/enable `blender_addon/studio_blender_bridge` inside Blender 5.2, open the **3D View → N-Panel → Studio MCP** sidebar, click **Start Bridge** (default port `9876`), and call `session_connect(mode="live", port=9876)` to inspect and edit live alongside the agent.

## Running the Automated Test Suite
```powershell
python "C:\Users\Michael\Documents\00 - apps\game-studio-kit\plugins\studio-blender-mcp\tests\test_mcp_server.py"
```
