"""Headless Blender 5.2+ smoke test for studio-miniature-sculpt."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC_DIR))

from studio_miniature_sculpt import (
    add_braided_rope_and_hook,
    add_hollow_buckle,
    add_laced_dnd_boot,
    author_humanoid_locomotion_clips,
    bake_miniature_paint_job,
    build_collision_proxy,
    build_hem_uv_cloth_sheet,
    build_heroic_miniature_head,
    build_sculpted_dnd_head,
    build_sculpted_dnd_hood,
    finish_hard_surface_part,
    make_flat_material,
    make_miniature_material,
    make_resin_grey_material,
    shrinkwrap_gear_part,
    simulate_and_bake_cloth,
    voxel_sculpt_part,
)


def main() -> int:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with tempfile.TemporaryDirectory() as tmp:
        tex_dir = Path(tmp)
        m_body = make_flat_material("smoke_body", "#29717B", roughness=0.8)
        m_face = make_miniature_material("smoke_face", tex_dir, "mini_face_smoke")
        m_cloth = make_miniature_material("smoke_cloth", tex_dir, "mini_cloth_smoke", "#29717B", trim_hex="#E8B84E")
        m_belt = make_miniature_material("smoke_belt", tex_dir, "mini_leather_painted", "#6B4428")

        root = bpy.data.objects.new("ActorRoot", None)
        bpy.context.scene.collection.objects.link(root)

        # 1. Voxel-remesh torso
        bm_t = bmesh.new()
        bmesh.ops.create_uvsphere(bm_t, u_segments=12, v_segments=8, radius=0.20, matrix=Matrix.Translation((0, 0, 0.85)))
        bmesh.ops.create_uvsphere(bm_t, u_segments=12, v_segments=8, radius=0.16, matrix=Matrix.Translation((0, 0, 0.65)))
        torso = voxel_sculpt_part("Torso", bm_t, m_body, parent=root, voxel_size=0.018, smooth_iters=3, decimate_ratio=0.5)
        assert len(torso.data.vertices) > 50, "Voxel torso empty"
        assert torso.data.uv_layers, "Voxel torso missing UVMap"

        # 2. Voxel-remesh head with painted heroic face map
        head = build_heroic_miniature_head("Head", m_face, parent=root, center=(0, 0, 1.22), voxel_size=0.012, decimate_ratio=0.55)
        assert len(head.data.vertices) > 50, "Head empty"

        # 3. Real headless cloth simulation over collision proxy
        proxy = build_collision_proxy([torso, head], voxel_size=0.03)
        bm_c = bmesh.new()
        rows = [[(-0.18 + 0.045 * c, 0.22 + 0.02 * r, 1.02 - 0.06 * r) for c in range(9)] for r in range(7)]
        build_hem_uv_cloth_sheet(bm_c, rows)
        cape = simulate_and_bake_cloth(
            "Cape", bm_c, lambda co: co.z > 0.99, proxy, m_cloth, parent=root,
            frames=12, wind_strength=40.0, solidify_thickness=0.012, subsurf_levels=0,
        )
        bpy.data.objects.remove(proxy, do_unlink=True)
        assert len(cape.data.vertices) > 20, "Cloth cape empty"
        assert cape.data.uv_layers, "Cloth cape lost UVs"

        # 4. Shrinkwrap belt strap
        bm_s = bmesh.new()
        rows_b = [[(-0.14 + 0.04 * c, -0.25, 0.72 + 0.04 * r) for c in range(8)] for r in range(3)]
        build_hem_uv_cloth_sheet(bm_s, rows_b)
        belt = shrinkwrap_gear_part("Belt", bm_s, torso, m_belt, parent=root, offset=0.01, solidify_thickness=0.012, subsurf_levels=0)
        assert len(belt.data.vertices) > 10, "Shrinkwrap belt empty"

        # 5. Whole-character BVHTree paint bake
        bake_miniature_paint_job([root], ray_count=16, max_ao_dist=0.25)
        for obj in (torso, head, cape, belt):
            assert obj.data.color_attributes.get("Color") is not None, f"Missing Color on {obj.name}"

        # 6. Parametric 8-phase humanoid locomotion clips (walk + run)
        l_leg = bpy.data.objects.new("LeftLeg", None)
        r_leg = bpy.data.objects.new("RightLeg", None)
        l_knee = bpy.data.objects.new("LeftKnee", None)
        r_knee = bpy.data.objects.new("RightKnee", None)
        l_arm = bpy.data.objects.new("LeftArm", None)
        r_arm = bpy.data.objects.new("RightArm", None)
        l_elb = bpy.data.objects.new("LeftElbow", None)
        r_elb = bpy.data.objects.new("RightElbow", None)
        for o in (l_leg, r_leg, l_knee, r_knee, l_arm, r_arm, l_elb, r_elb):
            bpy.context.scene.collection.objects.link(o)
        author_humanoid_locomotion_clips({
            "body": root, "left_leg": l_leg, "right_leg": r_leg, "left_knee": l_knee, "right_knee": r_knee,
            "left_arm": l_arm, "right_arm": r_arm, "left_elbow": l_elb, "right_elbow": r_elb,
        }, preset="agile_rogue")
        track_names = {tr.name for tr in root.animation_data.nla_tracks}
        assert "walk" in track_names and "run" in track_names, f"Missing walk/run tracks: {track_names}"

        print("STUDIO_MINIATURE_SCULPT_SMOKE_TEST_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
