# Character Kit v3 — External CC0 Asset Provenance

All external assets referenced or stored in `game-studio-kit/assets/character_kit/` are strictly verified **CC0 1.0 Universal (Public Domain)** so they are safe for commercial release (Steam, console, etc.) with no copyleft or NC restrictions.

| Pack | Source URL | License | Local Location | Tracked in Git? | Bytes | SHA-256 |
|---|---|---|---|---|---|---|
| **Quaternius Universal Animation Library** (Godot Standard, 53 bones, 46 clips) | `https://raw.githubusercontent.com/J-Ponzo/gltf-universal-animation-library/main/glTF/AnimationLibrary_Godot_Standard.gltf` | CC0 1.0 Universal | `mocap/quaternius_ual/AnimationLibrary_Godot_Standard.gltf` | Yes | 2,459,987 | `0FF075C7AD6855C5C2C37A171592EE8F0D6AB2F58259E2BE77A9B63DD8027765` |
| **Quaternius Universal Animation Library** (`.bin`) | `https://raw.githubusercontent.com/J-Ponzo/gltf-universal-animation-library/main/glTF/AnimationLibrary_Godot_Standard.bin` | CC0 1.0 Universal | `mocap/quaternius_ual/AnimationLibrary_Godot_Standard.bin` | Yes | 1,587,224 | `6E65377D81558333C4093DBB144A48FD19019343D82B1A3A7992A98EC0E0543C` |
| **Quaternius UAL License** | `https://raw.githubusercontent.com/J-Ponzo/gltf-universal-animation-library/main/LICENSE` | CC0 1.0 Universal | `mocap/quaternius_ual/LICENSE` | Yes | 7,048 | `A2010F343487D3F7618AFFE54F789F5487602331C0A8D03F49E9A7C547CF0499` |
| **MakeHuman Official CC0 System Assets** (clothes, shoes, hair, eyes, teeth, rigs) | `https://files.makehumancommunity.org/asset_packs/makehuman_system_assets/makehuman_system_assets_cc0.zip` | CC0 1.0 Universal | `mpfb_cc0_assets/extracted/` (fetch via `fetch_cc0_assets.ps1`) | Archive & extracted gitignored; `ASSET_INDEX.md` tracked | 280,737,770 | `B542127A8E25547C7C29C19F2D1D2ADB9A664C80396ECD694095DBC8028A0107` |

## Re-fetching Gitignored Assets

```powershell
powershell -ExecutionPolicy Bypass -File assets/character_kit/fetch_cc0_assets.ps1
```
