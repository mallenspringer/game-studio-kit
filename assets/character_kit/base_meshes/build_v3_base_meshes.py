"""Build realistic-heroic v3 MPFB2 base meshes (native `game_engine` rig + artist weights).

Outputs:
  assets/character_kit/base_meshes/heroic_rogue_v3_base.blend
"""

from __future__ import annotations

import sys
from pathlib import Path

import bpy

THIS_DIR = Path(__file__).resolve().parent
STUDIO_KIT = THIS_DIR.parents[2]
RIG_SRC = STUDIO_KIT / "libraries" / "blender" / "studio-character-rig" / "src"
if str(RIG_SRC) not in sys.path:
    sys.path.insert(0, str(RIG_SRC))

from studio_mpfb_rig import STUDIO_HERO_HEIGHT_M, create_mpfb_heroic_rigged_base


def reset_empty_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    scene.render.engine = "BLENDER_EEVEE"


def main() -> None:
    reset_empty_scene()
    body, eyes, arm_obj = create_mpfb_heroic_rigged_base(
        gender=0.72,
        age=0.46,
        muscle=0.62,
        weight=0.40,
        proportions=0.55,
        head_scale=1.03,
        hand_scale=1.00,
        foot_scale=1.00,
        target_height=STUDIO_HERO_HEIGHT_M,
    )
    out_blend = THIS_DIR / "heroic_rogue_v3_base.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    print(
        f"[V3_BASE] Saved {out_blend} | body_verts={len(body.data.vertices)} "
        f"| bones={len(arm_obj.data.bones)} | scale={tuple(arm_obj.scale)}"
    )


if __name__ == "__main__":
    main()
