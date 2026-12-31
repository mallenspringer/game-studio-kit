"""Blender 5.2 Geometry Nodes sculpted tabletop miniature hair grooming (`StudioHairClumps`).

Uses `closest_point_on_mesh` scalp projection so crown, side, AND rear/nape locks hug
the skull cleanly with zero bald patches, then converts to a clean Head-weighted mesh.
"""

from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Vector


def create_fluted_profile_curve(
    name: str = "StudioHairLockProfile",
    ridge_count: int = 6,
    ridge_depth: float = 0.28,
    flattening: float = 0.62,
    samples: int = 40,
) -> bpy.types.Object:
    curve_data = bpy.data.curves.new(name=name, type="CURVE")
    curve_data.dimensions = "2D"
    spline = curve_data.splines.new("POLY")
    spline.points.add(samples - 1)
    spline.use_cyclic_u = True
    for i in range(samples):
        ang = (i / samples) * math.tau
        wave = abs(math.cos(ang * ridge_count * 0.5))
        r = 1.0 - ridge_depth * (1.0 - wave ** 0.72)
        spline.points[i].co = (math.cos(ang) * r, math.sin(ang) * r * flattening, 0.0, 1.0)
    obj = bpy.data.objects.new(name, curve_data)
    bpy.context.scene.collection.objects.link(obj)
    obj.hide_render = True
    return obj


def build_studio_hair_clumps_nodegroup(
    name: str = "StudioHairClumps",
    profile_obj: bpy.types.Object | None = None,
    base_radius: float = 0.021,
    tip_taper: float = 1.18,
    twist_radians: float = 0.40,
    resample_count: int = 16,
) -> bpy.types.NodeTree:
    old = bpy.data.node_groups.get(name)
    if old is not None:
        bpy.data.node_groups.remove(old)

    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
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
    n_resample.inputs["Count"].default_value = resample_count

    n_spline_p = nodes.new("GeometryNodeSplineParameter")
    n_ramp = nodes.new("ShaderNodeFloatCurve")
    pts = n_ramp.mapping.curves[0].points
    pts[0].location = (0.0, 0.74)
    pts[1].location = (1.0, 0.08)
    pts.new(0.16, 1.0)
    pts.new(0.62, 0.72)
    n_ramp.mapping.update()

    n_pow = nodes.new("ShaderNodeMath")
    n_pow.operation = "POWER"
    n_pow.inputs[1].default_value = tip_taper

    n_mul_r = nodes.new("ShaderNodeMath")
    n_mul_r.operation = "MULTIPLY"
    n_mul_r.inputs[1].default_value = base_radius

    n_mul_twist = nodes.new("ShaderNodeMath")
    n_mul_twist.operation = "MULTIPLY"
    n_mul_twist.inputs[1].default_value = twist_radians
    n_set_tilt = nodes.new("GeometryNodeSetCurveTilt")

    n_obj_info = nodes.new("GeometryNodeObjectInfo")
    n_obj_info.transform_space = "RELATIVE"
    if profile_obj is not None:
        n_obj_info.inputs["Object"].default_value = profile_obj

    n_c2m = nodes.new("GeometryNodeCurveToMesh")
    n_c2m.inputs["Fill Caps"].default_value = True

    n_smooth = nodes.new("GeometryNodeSetShadeSmooth")
    n_smooth.inputs["Shade Smooth"].default_value = True

    links.new(n_in.outputs["Geometry"], n_resample.inputs["Curve"])
    links.new(n_spline_p.outputs["Factor"], n_ramp.inputs["Value"])
    links.new(n_ramp.outputs["Value"], n_pow.inputs[0])
    links.new(n_pow.outputs["Value"], n_mul_r.inputs[0])
    links.new(n_spline_p.outputs["Factor"], n_mul_twist.inputs[0])
    links.new(n_resample.outputs["Curve"], n_set_tilt.inputs["Curve"])
    links.new(n_mul_twist.outputs["Value"], n_set_tilt.inputs["Tilt"])

    links.new(n_set_tilt.outputs["Curve"], n_c2m.inputs["Curve"])
    links.new(n_obj_info.outputs["Geometry"], n_c2m.inputs["Profile Curve"])
    # Blender 5.2 CurveToMesh drives profile width via the Scale socket.
    if "Scale" in n_c2m.inputs:
        links.new(n_mul_r.outputs["Value"], n_c2m.inputs["Scale"])

    links.new(n_c2m.outputs["Mesh"], n_smooth.inputs["Geometry"])
    links.new(n_smooth.outputs["Geometry"], n_out.inputs["Geometry"])
    return ng


def _head_center_and_radius(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None) -> tuple[Vector, float]:
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        hb = arm_obj.data.bones["Head"]
        hc = arm_obj.matrix_world @ ((hb.head_local + hb.tail_local) * 0.5)
        h_len = (hb.tail_local - hb.head_local).length
        return Vector((hc.x, hc.y + 0.008, hc.z + h_len * 0.06)), max(0.088, h_len * 0.54)
    # Fallback from body AABB top
    zs = [v.co.z for v in body_obj.data.vertices]
    zmax = max(zs) if zs else 1.52
    return Vector((0.0, 0.008, zmax - 0.115)), 0.095


def project_curve_onto_scalp(
    body_obj: bpy.types.Object,
    points: list[Vector],
    skull_floor_z: float,
    outward_offset_m: float = 0.011,
) -> list[Vector]:
    """Project upper/mid lock control points outward from the actual skull mesh surface."""
    inv = body_obj.matrix_world.inverted()
    mw = body_obj.matrix_world
    nmat = mw.to_3x3()
    projected: list[Vector] = []
    n = len(points)
    for i, pt in enumerate(points):
        # Root & mid-skull points always snap outside the skull; free tips can flare slightly.
        is_free_tip = (i == n - 1) and (pt.z < skull_floor_z)
        hit, loc, nrm, _ = body_obj.closest_point_on_mesh(inv @ pt)
        if hit:
            wloc = mw @ loc
            wnrm = (nmat @ nrm).normalized()
            radial = pt - wloc
            if is_free_tip:
                if radial.dot(wnrm) < outward_offset_m * 0.65:
                    projected.append(wloc + wnrm * (outward_offset_m * 0.65))
                else:
                    projected.append(pt)
            else:
                # Guarantee chord between NURBS control points stays cleanly outside curved skull
                lift = outward_offset_m + (0.010 if i in (1, 2, 3) else 0.004)
                projected.append(wloc + wnrm * lift)
        else:
            projected.append(pt)
    return projected


def _build_scalp_cap(body_obj: bpy.types.Object, head_c: Vector, head_r: float) -> bpy.types.Object:
    """Create a tight sculpted scalp cap around the upper/back cranium so zero skin gaps show."""
    bm = bmesh.new()
    bm.from_mesh(body_obj.data)
    to_del = []
    for v in bm.verts:
        p = body_obj.matrix_world @ v.co
        rel = p - head_c
        # Upper cranium + back of skull, strictly keeping forehead/face/ears exposed
        is_back_or_top = (rel.z > head_r * 0.42 and rel.y > -head_r * 0.85) or (
            rel.y > head_r * 0.12 and rel.z > -head_r * 0.68
        )
        if not is_back_or_top or rel.length > head_r * 1.42:
            to_del.append(v)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="VERTS")
    for v in bm.verts:
        v.co += v.normal * 0.0075
    mesh = bpy.data.meshes.new("_HairScalpCapMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    cap = bpy.data.objects.new("_HairScalpCap", mesh)
    bpy.context.scene.collection.objects.link(cap)
    return cap


def _add_lock_spline(curve_data: bpy.types.Curve, points: list[Vector], radii: list[float] | None = None) -> None:
    sp = curve_data.splines.new("NURBS")
    sp.points.add(len(points) - 1)
    sp.use_endpoint_u = True
    sp.order_u = min(4, len(points))
    for i, pt in enumerate(points):
        sp.points[i].co = (pt.x, pt.y, pt.z, 1.0)
        if radii is not None:
            sp.points[i].radius = radii[i]


def groom_hair_preset(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    preset: str = "rogue_swept",
    base_radius: float = 0.020,
    material: bpy.types.Material | None = None,
) -> bpy.types.Object:
    """Build sculpted layered miniature hair mesh projected onto body_obj and weighted to Head."""
    head_c, head_r = _head_center_and_radius(body_obj, arm_obj)
    skull_floor_z = head_c.z - head_r * 0.25

    def pt(x: float, y: float, z: float) -> Vector:
        return Vector((head_c.x + x * head_r, head_c.y + y * head_r, head_c.z + z * head_r))

    cd = bpy.data.curves.new("_StudioHairGuides", type="CURVE")
    cd.dimensions = "3D"
    cd.resolution_u = 10

    def add_projected(raw_pts: list[Vector], radii: list[float] | None = None, off: float = 0.011) -> None:
        proj = project_curve_onto_scalp(body_obj, raw_pts, skull_floor_z, outward_offset_m=off)
        _add_lock_spline(cd, proj, radii)

    # 1. Asymmetrical bangs / fringe framing brow without covering eyes
    bang_len = 0.22 if preset == "hooded_fringe" else (0.14 if preset == "short_heroic" else 0.18)
    for ox, tx, tz in (
        (0.18, -0.44, bang_len),
        (0.24, -0.18, bang_len + 0.08),
        (0.08, -0.68, bang_len - 0.06),
        (0.30, 0.56, bang_len),
        (0.36, 0.78, bang_len - 0.10),
    ):
        add_projected(
            [
                pt(ox, -0.35, 1.05),
                pt((ox + tx) * 0.5, -0.88, 0.80),
                pt(tx * 0.92, -1.04, 0.48),
                pt(tx, -0.96, tz),
            ],
            [0.95, 1.15, 0.92, 0.48],
            off=0.012,
        )

    # 2. Crown & upper-back overlapping flow locks (covers top & rear dome completely)
    for i in range(-4, 5):
        sx = i * 0.18
        drop_z = -0.66 if preset == "rogue_swept" else (-0.42 if preset == "short_heroic" else -0.58)
        add_projected(
            [
                pt(sx * 0.55, -0.45, 1.08),
                pt(sx * 0.82, 0.10, 1.12),
                pt(sx * 1.00, 0.76, 0.72),
                pt(sx * 0.98, 1.08, 0.10),
                pt(sx * 0.85, 0.96, drop_z + abs(i) * 0.04),
            ],
            [0.95, 1.18, 1.16, 0.96, 0.46],
            off=0.022,
        )

    # 3. Layered side locks framing temples & ears
    for side in (-1.0, 1.0):
        for j, (y_off, z_drop) in enumerate(((-0.24, -0.30), (0.04, -0.44), (0.32, -0.52))):
            add_projected(
                [
                    pt(side * (0.58 + j * 0.05), y_off * 0.4, 0.84 - j * 0.08),
                    pt(side * 0.96, y_off + 0.12, 0.42 - j * 0.06),
                    pt(side * 1.02, y_off + 0.24, -0.06 - j * 0.08),
                    pt(side * 0.92, y_off + 0.30, z_drop),
                ],
                [0.95, 1.10, 0.90, 0.42],
                off=0.018,
            )

    # 4. Lower nape filler locks so rear silhouette is lush & layered from every angle
    for i in range(-3, 4):
        ox = i * 0.21
        add_projected(
            [
                pt(ox * 0.72, 0.56, 0.46),
                pt(ox * 0.90, 0.98, 0.06),
                pt(ox * 0.86, 0.96, -0.42 + abs(i) * 0.05),
                pt(ox * 0.76, 0.82, -0.78 + abs(i) * 0.07),
            ],
            [0.95, 1.12, 0.88, 0.42],
            off=0.024,
        )

    guides = bpy.data.objects.new("_StudioHairGuides", cd)
    bpy.context.scene.collection.objects.link(guides)

    profile = create_fluted_profile_curve(name="_StudioHairProfile", ridge_count=6, ridge_depth=0.28, flattening=0.62)
    ng = build_studio_hair_clumps_nodegroup(
        name="StudioHairClumps",
        profile_obj=profile,
        base_radius=base_radius,
        tip_taper=1.16,
        twist_radians=0.40,
        resample_count=16,
    )
    mod = guides.modifiers.new("HairClumps", "NODES")
    mod.node_group = ng

    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    ev = guides.evaluated_get(deps)
    hair_mesh = bpy.data.meshes.new_from_object(ev)
    hair_obj = bpy.data.objects.new("Hair", hair_mesh)
    bpy.context.scene.collection.objects.link(hair_obj)

    scalp_cap = _build_scalp_cap(body_obj, head_c, head_r)

    # Join scalp cap + fluted locks into one clean 'Hair' mesh
    bpy.ops.object.select_all(action="DESELECT")
    hair_obj.select_set(True)
    scalp_cap.select_set(True)
    bpy.context.view_layer.objects.active = hair_obj
    bpy.ops.object.join()

    # Clean up temporary curve & profile helpers
    bpy.data.objects.remove(guides, do_unlink=True)
    bpy.data.curves.remove(cd, do_unlink=True)
    p_data = profile.data
    bpy.data.objects.remove(profile, do_unlink=True)
    bpy.data.curves.remove(p_data, do_unlink=True)

    for p in hair_obj.data.polygons:
        p.use_smooth = True

    if material is None:
        material = bpy.data.materials.get("StudioHairResin") or bpy.data.materials.new("StudioHairResin")
        material.use_nodes = True
        bsdf = material.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (0.20, 0.21, 0.25, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.44
    hair_obj.data.materials.clear()
    hair_obj.data.materials.append(material)

    # Bind 100% rigidly to Head bone via Armature modifier (consistent with v2 rig)
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        hair_obj.parent = arm_obj
        vg = hair_obj.vertex_groups.new(name="Head")
        all_idx = [v.index for v in hair_obj.data.vertices]
        vg.add(all_idx, 1.0, "REPLACE")
        amod = hair_obj.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj

    return hair_obj
