"""Spike 2: Blender 5.2 Geometry Nodes sculpted tabletop miniature hair clumps (`StudioHairClumps`).

Builds a reusable node group saved to:
  assets/character_kit/base_meshes/studio_hair_clumps_lib.blend
and renders layered rogue hair close-ups (front, 3/4, back) over heroic_rogue_base.blend.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from mpfb_common import (
    BASE_MESHES_DIR,
    OUT_DIR,
    aim_camera,
    ensure_dirs,
    get_vgroup_centroid,
    make_dark_resin_material,
    setup_studio_raking_lights,
    world_aabb,
)


def _create_fluted_profile_curve(
    name: str = "HairLockProfile",
    ridge_count: int = 6,
    ridge_depth: float = 0.24,
    flattening: float = 0.62,
    samples: int = 48,
) -> bpy.types.Object:
    """Create a closed fluted oval cross-section curve mimicking sculpted miniature hair strands."""
    curve_data = bpy.data.curves.new(name=name, type="CURVE")
    curve_data.dimensions = "2D"
    spline = curve_data.splines.new("POLY")
    spline.points.add(samples - 1)
    spline.use_cyclic_u = True
    for i in range(samples):
        ang = (i / samples) * math.tau
        # Sharp pinched grooves between rounded sculpted strand ridges
        wave = abs(math.cos(ang * ridge_count * 0.5))
        r = 1.0 - ridge_depth * (1.0 - wave ** 0.72)
        x = math.cos(ang) * r
        y = math.sin(ang) * r * flattening
        spline.points[i].co = (x, y, 0.0, 1.0)
    obj = bpy.data.objects.new(name, curve_data)
    bpy.context.scene.collection.objects.link(obj)
    obj.hide_render = True
    return obj


def build_studio_hair_clumps_nodegroup(
    name: str = "StudioHairClumps",
    profile_obj: bpy.types.Object | None = None,
    base_radius: float = 0.024,
    tip_taper: float = 1.15,
    twist_radians: float = 0.45,
) -> bpy.types.NodeTree:
    """Build reusable Blender 5.2 Geometry Nodes group sweeping fluted tapered locks along guide curves."""
    old = bpy.data.node_groups.get(name)
    if old is not None:
        bpy.data.node_groups.remove(old)

    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    s_base_r = ng.interface.new_socket("Base Radius", in_out="INPUT", socket_type="NodeSocketFloat")
    s_base_r.default_value = base_radius
    s_taper = ng.interface.new_socket("Tip Taper", in_out="INPUT", socket_type="NodeSocketFloat")
    s_taper.default_value = tip_taper
    s_twist = ng.interface.new_socket("Twist Radians", in_out="INPUT", socket_type="NodeSocketFloat")
    s_twist.default_value = twist_radians
    s_profile = ng.interface.new_socket("Profile Object", in_out="INPUT", socket_type="NodeSocketObject")
    if profile_obj is not None:
        s_profile.default_value = profile_obj
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes = ng.nodes
    links = ng.links

    n_in = nodes.new("NodeGroupInput")
    n_out = nodes.new("NodeGroupOutput")

    n_resample = nodes.new("GeometryNodeResampleCurve")
    if hasattr(n_resample, "mode"):
        n_resample.mode = "COUNT"
    elif "Mode" in n_resample.inputs:
        n_resample.inputs["Mode"].default_value = "Count"
    n_resample.inputs["Count"].default_value = 20

    n_spline_p = nodes.new("GeometryNodeSplineParameter")

    # Radius profile: slight swell near root (factor ~0.12), smooth taper to sharp miniature tip
    n_ramp = nodes.new("ShaderNodeFloatCurve")
    pts = n_ramp.mapping.curves[0].points
    pts[0].location = (0.0, 0.72)
    pts[1].location = (1.0, 0.06)
    pts.new(0.18, 1.0)
    pts.new(0.62, 0.72)
    n_ramp.mapping.update()

    n_pow = nodes.new("ShaderNodeMath")
    n_pow.operation = "POWER"

    n_mul_r = nodes.new("ShaderNodeMath")
    n_mul_r.operation = "MULTIPLY"

    n_set_r = nodes.new("GeometryNodeSetCurveRadius")

    # Gentle twist along the lock
    n_mul_twist = nodes.new("ShaderNodeMath")
    n_mul_twist.operation = "MULTIPLY"
    n_set_tilt = nodes.new("GeometryNodeSetCurveTilt")

    # Object Info for fluted cross-section profile
    n_obj_info = nodes.new("GeometryNodeObjectInfo")
    n_obj_info.transform_space = "RELATIVE"

    n_c2m = nodes.new("GeometryNodeCurveToMesh")
    n_c2m.inputs["Fill Caps"].default_value = True

    n_smooth = nodes.new("GeometryNodeSetShadeSmooth")
    n_smooth.inputs["Shade Smooth"].default_value = True

    links.new(n_in.outputs["Geometry"], n_resample.inputs["Curve"])
    links.new(n_spline_p.outputs["Factor"], n_ramp.inputs["Value"])
    links.new(n_ramp.outputs["Value"], n_pow.inputs[0])
    n_pow.inputs[1].default_value = tip_taper
    links.new(n_pow.outputs["Value"], n_mul_r.inputs[0])
    n_mul_r.inputs[1].default_value = base_radius

    links.new(n_resample.outputs["Curve"], n_set_r.inputs["Curve"])
    links.new(n_mul_r.outputs["Value"], n_set_r.inputs["Radius"])

    links.new(n_spline_p.outputs["Factor"], n_mul_twist.inputs[0])
    n_mul_twist.inputs[1].default_value = twist_radians
    links.new(n_set_r.outputs["Curve"], n_set_tilt.inputs["Curve"])
    links.new(n_mul_twist.outputs["Value"], n_set_tilt.inputs["Tilt"])

    if profile_obj is not None:
        n_obj_info.inputs["Object"].default_value = profile_obj
    links.new(n_set_tilt.outputs["Curve"], n_c2m.inputs["Curve"])
    links.new(n_obj_info.outputs["Geometry"], n_c2m.inputs["Profile Curve"])
    if "Scale" in n_c2m.inputs:
        links.new(n_mul_r.outputs["Value"], n_c2m.inputs["Scale"])

    links.new(n_c2m.outputs["Mesh"], n_smooth.inputs["Geometry"])
    links.new(n_smooth.outputs["Geometry"], n_out.inputs["Geometry"])
    return ng


def _build_scalp_cap(body: bpy.types.Object) -> bpy.types.Object:
    """Duplicate the MPFB2 scalp vertex group slightly inflated so hair never shows bald seams."""
    vg = body.vertex_groups.get("scalp")
    if vg is None:
        raise RuntimeError("Missing 'scalp' vertex group on base mesh.")
    vg_idx = vg.index

    bm = bmesh.new()
    bm.from_mesh(body.data)
    deform = bm.verts.layers.deform.active
    to_del = []
    for v in bm.verts:
        d = v[deform] if deform is not None else {}
        if vg_idx not in d or d[vg_idx] < 0.25:
            to_del.append(v)
    bmesh.ops.delete(bm, geom=to_del, context="VERTS")
    for v in bm.verts:
        v.co += v.normal * 0.0085
    mesh = bpy.data.meshes.new("HairScalpCapMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    cap = bpy.data.objects.new("HairScalpCap", mesh)
    bpy.context.scene.collection.objects.link(cap)
    return cap


def _add_lock_spline(curve_data: bpy.types.Curve, points: list[tuple[float, float, float]], radii: list[float] | None = None) -> None:
    sp = curve_data.splines.new("NURBS")
    sp.points.add(len(points) - 1)
    sp.use_endpoint_u = True
    sp.order_u = min(4, len(points))
    for i, pt in enumerate(points):
        sp.points[i].co = (pt[0], pt[1], pt[2], 1.0)
        if radii is not None:
            sp.points[i].radius = radii[i]


def _author_rogue_hair_curves(head_center: Vector, head_radius: float) -> bpy.types.Object:
    """Create 26 structured guide curves framing a swept, rugged tabletop rogue hairstyle."""
    cd = bpy.data.curves.new("RogueHairGuides", type="CURVE")
    cd.dimensions = "3D"
    cd.resolution_u = 12
    hx, hy, hz = head_center.x, head_center.y, head_center.z
    r = head_radius

    def pt(x: float, y: float, z: float) -> tuple[float, float, float]:
        return (hx + x * r, hy + y * r, hz + z * r)

    # Part offset slightly right of center (character faces -Y)
    # 1. Asymmetrical swept bangs framing forehead without covering eyes
    bang_specs = [
        ([pt(0.20, -0.35, 1.05), pt(0.02, -0.84, 0.88), pt(-0.26, -1.04, 0.56), pt(-0.46, -0.96, 0.24)], [1.15, 1.25, 0.95, 0.55]),
        ([pt(0.26, -0.25, 1.08), pt(0.18, -0.80, 0.92), pt(-0.04, -1.06, 0.62), pt(-0.20, -1.02, 0.34)], [1.1, 1.2, 0.9, 0.5]),
        ([pt(0.12, -0.40, 1.02), pt(-0.18, -0.88, 0.84), pt(-0.52, -0.95, 0.48), pt(-0.70, -0.78, 0.14)], [1.05, 1.15, 0.88, 0.45]),
        ([pt(0.32, -0.22, 1.03), pt(0.46, -0.74, 0.84), pt(0.66, -0.78, 0.42), pt(0.76, -0.58, 0.04)], [1.05, 1.15, 0.85, 0.45]),
        ([pt(0.38, -0.10, 0.99), pt(0.64, -0.58, 0.72), pt(0.84, -0.52, 0.26), pt(0.88, -0.32, -0.16)], [1.0, 1.1, 0.82, 0.45]),
    ]
    for pts, rads in bang_specs:
        _add_lock_spline(cd, pts, rads)

    # 2. Crown volume locks sweeping back & over the skull dome
    for side in (-1.0, 1.0):
        for k in range(4):
            sx = side * (0.10 + k * 0.22)
            mid_x = side * (0.20 + k * 0.24)
            end_x = side * (0.16 + k * 0.21)
            pts = [
                pt(sx, -0.25 + k * 0.10, 1.08 - k * 0.06),
                pt(mid_x, 0.25 + k * 0.08, 1.16 - k * 0.08),
                pt(mid_x * 1.05, 0.84 + k * 0.04, 0.76 - k * 0.12),
                pt(end_x, 1.04, 0.16 - k * 0.14),
                pt(end_x * 0.92, 0.94, -0.44 - k * 0.06),
            ]
            _add_lock_spline(cd, pts, [1.05, 1.28, 1.15, 0.9, 0.48])

    # 3. Layered side-swept locks draping behind ears & slightly forward past jaw
    for side in (-1.0, 1.0):
        for j, (y_off, z_drop, flare) in enumerate(((-0.26, -0.38, 0.96), (-0.02, -0.52, 1.02), (0.26, -0.58, 1.04))):
            pts = [
                pt(side * (0.58 + j * 0.06), y_off * 0.4, 0.82 - j * 0.08),
                pt(side * (0.94 + j * 0.03), y_off + 0.12, 0.42 - j * 0.06),
                pt(side * flare, y_off + 0.22, -0.06 - j * 0.08),
                pt(side * (flare - 0.10), y_off + 0.30, z_drop),
            ]
            _add_lock_spline(cd, pts, [1.0, 1.12, 0.92, 0.42])

    # 4. Nape & center back tapered layers
    for i in range(-3, 4):
        ox = i * 0.20
        pts = [
            pt(ox * 0.75, 0.50, 0.94 - abs(i) * 0.06),
            pt(ox * 0.95, 0.98, 0.48 - abs(i) * 0.06),
            pt(ox * 1.02, 1.08, -0.08 - abs(i) * 0.05),
            pt(ox * 0.88, 0.96, -0.64 + abs(i) * 0.08),
        ]
        _add_lock_spline(cd, pts, [1.1, 1.25, 0.98, 0.45])

    obj = bpy.data.objects.new("RogueHairGuides", cd)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def main() -> None:
    ensure_dirs()
    base_blend = BASE_MESHES_DIR / "heroic_rogue_base.blend"
    bpy.ops.wm.open_mainfile(filepath=str(base_blend))
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"

    body = bpy.data.objects["HeroBody"]
    head_c = get_vgroup_centroid(body, "joint-head")
    if head_c is None:
        head_c = Vector((0.0, 0.0, 1.48))
    # Crown center slightly above joint-head centroid
    crown_c = Vector((0.0, 0.008, head_c.z + 0.055))
    head_r = 0.098

    profile = _create_fluted_profile_curve(ridge_count=6, ridge_depth=0.28, flattening=0.64)
    ng = build_studio_hair_clumps_nodegroup(
        "StudioHairClumps",
        profile_obj=profile,
        base_radius=0.024,
        tip_taper=1.15,
        twist_radians=0.45,
    )
    scalp_cap = _build_scalp_cap(body)
    guides = _author_rogue_hair_curves(crown_c, head_r)

    mod = guides.modifiers.new("HairClumps", "NODES")
    mod.node_group = ng
    # Blender 5.2 uses node-group socket defaults directly (or mod.properties in newer UI).
    # Also ensure the Object Info node default holds the profile directly for headless eval.
    for node in ng.nodes:
        if node.bl_idname == "GeometryNodeObjectInfo":
            node.inputs["Object"].default_value = profile

    hair_mat = make_dark_resin_material("StudioHairResin", color=(0.24, 0.25, 0.28, 1.0))
    scalp_cap.data.materials.clear()
    scalp_cap.data.materials.append(hair_mat)
    guides.data.materials.clear()
    guides.data.materials.append(hair_mat)

    # Save reusable Geometry Nodes library blend
    lib_blend = BASE_MESHES_DIR / "studio_hair_clumps_lib.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(lib_blend))

    # Measure evaluated vertex/face count
    deps = bpy.context.evaluated_depsgraph_get()
    ev = guides.evaluated_get(deps)
    hair_mesh = ev.to_mesh()
    hmins, hmaxs = world_aabb([guides])
    print(
        f"[SPIKE2] Saved {lib_blend.name}: hair_verts={len(hair_mesh.vertices)}, "
        f"hair_faces={len(hair_mesh.polygons)}, bbox=({tuple(round(x,3) for x in hmins)}, {tuple(round(x,3) for x in hmaxs)})"
    )
    ev.to_mesh_clear()

    # Render front, 3/4, and back close-ups
    setup_studio_raking_lights(crown_c, radius=0.45)
    cam_data = bpy.data.cameras.new("HairCam")
    cam = bpy.data.objects.new("HairCam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    scene.render.resolution_x = 560
    scene.render.resolution_y = 560
    scene.eevee.taa_render_samples = 24

    for tag, az, el in (
        ("front", 0.0, 6.0),
        ("34", 42.0, 10.0),
        ("back", 162.0, 10.0),
    ):
        aim_camera(cam, crown_c + Vector((0.0, -0.01, -0.03)), distance=0.62, azimuth_deg=az, elevation_deg=el, lens_mm=80.0)
        out_p = OUT_DIR / f"spike02_hair_closeup_{tag}.png"
        scene.render.filepath = str(out_p)
        bpy.ops.render.render(write_still=True)
        print(f"[SPIKE2] Rendered {out_p}")


if __name__ == "__main__":
    main()
