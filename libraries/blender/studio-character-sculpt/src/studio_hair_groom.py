"""Blender 5.2 Geometry Nodes sculpted tabletop miniature hair grooming (`StudioHairClumps`).

Uses dense POLY curves with Catmull-Rom interpolation + per-sample `closest_point_on_mesh`
scalp projection so crown, side, AND rear/nape locks hug the skull cleanly with ZERO
convex-hull inward pull or back-of-head bald patches.
"""

from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Vector


def create_fluted_profile_curve(
    name: str = "StudioHairLockProfile",
    ridge_count: int = 6,
    ridge_depth: float = 0.30,
    flattening: float = 0.60,
    samples: int = 36,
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
    base_radius: float = 0.022,
    tip_taper: float = 1.15,
    twist_radians: float = 0.38,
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
    pts[0].location = (0.0, 0.76)
    pts[1].location = (1.0, 0.08)
    pts.new(0.18, 1.0)
    pts.new(0.64, 0.74)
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
    if "Scale" in n_c2m.inputs:
        links.new(n_mul_r.outputs["Value"], n_c2m.inputs["Scale"])

    links.new(n_c2m.outputs["Mesh"], n_smooth.inputs["Geometry"])
    links.new(n_smooth.outputs["Geometry"], n_out.inputs["Geometry"])
    return ng


def _head_center_and_radius(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None) -> tuple[Vector, float]:
    """Measure true skull center and radius from cranial vertices (excludes outer ears)."""
    neck_z = arm_obj.data.bones["Neck"].head_local.z if (arm_obj and "Neck" in arm_obj.data.bones) else 1.29
    mw = body_obj.matrix_world
    skull_pts = [
        mw @ v.co for v in body_obj.data.vertices
        if (mw @ v.co).z >= neck_z + 0.02 and abs((mw @ v.co).x) <= 0.105
    ]
    if len(skull_pts) >= 40:
        cx = (min(p.x for p in skull_pts) + max(p.x for p in skull_pts)) * 0.5
        cy = (min(p.y for p in skull_pts) + max(p.y for p in skull_pts)) * 0.5
        zmin = min(p.z for p in skull_pts)
        zmax = max(p.z for p in skull_pts)
        cz = (zmin + zmax) * 0.5 + 0.008
        rx = (max(p.x for p in skull_pts) - min(p.x for p in skull_pts)) * 0.5
        ry = (max(p.y for p in skull_pts) - min(p.y for p in skull_pts)) * 0.5
        return Vector((cx, cy, cz)), max(0.088, (rx + ry) * 0.52)
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        hb = arm_obj.data.bones["Head"]
        hc = arm_obj.matrix_world @ ((hb.head_local + hb.tail_local) * 0.5)
        h_len = (hb.tail_local - hb.head_local).length
        return Vector((hc.x, hc.y, hc.z + h_len * 0.05)), max(0.088, h_len * 0.54)
    zs = [v.co.z for v in body_obj.data.vertices]
    zmax = max(zs) if zs else 1.52
    return Vector((0.0, -0.048, zmax - 0.105)), 0.095


def _catmull_rom_resample(points: list[Vector], samples: int = 14) -> list[Vector]:
    """Smoothly interpolate control points into dense polyline samples."""
    if len(points) < 2:
        return list(points)
    ext = [points[0] + (points[0] - points[1])] + list(points) + [points[-1] + (points[-1] - points[-2])]
    n_seg = len(points) - 1
    out: list[Vector] = []
    for i in range(samples):
        u = (i / max(1, samples - 1)) * n_seg
        seg = min(n_seg - 1, int(u))
        t = u - seg
        t2 = t * t
        t3 = t2 * t
        p0, p1, p2, p3 = ext[seg], ext[seg + 1], ext[seg + 2], ext[seg + 3]
        val = 0.5 * (
            (2.0 * p1)
            + (-p0 + p2) * t
            + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
            + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
        )
        out.append(val)
    return out


def project_curve_onto_scalp(
    body_obj: bpy.types.Object,
    points: list[Vector],
    head_c: Vector,
    skull_floor_z: float,
    outward_offset_m: float = 0.012,
) -> list[Vector]:
    """Dense Catmull-Rom resample + outside-in spherical projection onto true outer skull surface."""
    dense = _catmull_rom_resample(points, samples=14)
    inv = body_obj.matrix_world.inverted()
    mw = body_obj.matrix_world
    nmat = mw.to_3x3()
    projected: list[Vector] = []
    n = len(dense)
    for i, pt in enumerate(dense):
        is_free_tip = (i >= n - 3) and (pt.z < skull_floor_z) and (pt.y < head_c.y + 0.03)
        # Keep lower front/side free hanging tips neatly tucked close to the head,
        # but always project rear crown/occipital locks onto the true skull surface.
        if is_free_tip:
            projected.append(pt)
            continue
        ray_dir = pt - head_c
        if ray_dir.length < 1e-4:
            ray_dir = Vector((0.0, 0.0, 1.0))
        ray_dir.normalize()
        probe = head_c + ray_dir * 0.24
        hit, loc, nrm, _ = body_obj.closest_point_on_mesh(inv @ probe)
        if hit:
            wloc = mw @ loc
            # Clamp distance from head_c so locks never jump onto neck/shoulders
            if (wloc - head_c).length > 0.145:
                projected.append(pt)
            else:
                projected.append(wloc + ray_dir * outward_offset_m)
        else:
            projected.append(pt)
    return projected


def _build_scalp_cap(body_obj: bpy.types.Object, head_c: Vector, head_r: float) -> bpy.types.Object:
    """Create a tight sculpted scalp cap covering crown, back skull, forehead hairline & temples."""
    eye_pos = body_obj.get("eye_left_pos")
    eye_z = float(eye_pos[2]) if eye_pos is not None else (head_c.z - head_r * 0.10)
    bm = bmesh.new()
    bm.from_mesh(body_obj.data)
    mw = body_obj.matrix_world
    to_del = []
    for v in bm.verts:
        p = mw @ v.co
        rel = p - head_c
        # Upper cranium + forehead hairline down to eye_z + 0.040
        in_crown = (p.z >= eye_z + 0.040) and (abs(rel.x) <= head_r * 1.15)
        # Rear skull coverage down to nape
        in_back = (rel.y > -head_r * 0.05) and (rel.z > -head_r * 0.88) and (abs(rel.x) <= head_r * 1.15)
        # Temple hairline framing sides of brow cleanly (excludes ears)
        in_temple = (abs(rel.x) >= head_r * 0.60) and (abs(rel.x) <= head_r * 1.05) and (p.z >= eye_z - 0.010) and (rel.y > -head_r * 0.58)
        if not (in_crown or in_back or in_temple) or rel.length > head_r * 1.55:
            to_del.append(v)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="VERTS")
    for v in bm.verts:
        v.co += v.normal * 0.0042
    mesh = bpy.data.meshes.new("_HairScalpCapMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    cap = bpy.data.objects.new("_HairScalpCap", mesh)
    bpy.context.scene.collection.objects.link(cap)
    return cap


def _add_lock_spline(curve_data: bpy.types.Curve, points: list[Vector]) -> None:
    """Write a dense POLY spline so Geometry Nodes follows projected skull points verbatim."""
    sp = curve_data.splines.new("POLY")
    sp.points.add(len(points) - 1)
    for i, pt in enumerate(points):
        sp.points[i].co = (pt.x, pt.y, pt.z, 1.0)


def groom_hair_preset(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    preset: str = "rogue_swept",
    base_radius: float = 0.022,
    material: bpy.types.Material | None = None,
) -> bpy.types.Object:
    """Build 360-degree sculpted miniature hair mesh projected onto body_obj and weighted to Head."""
    head_c, head_r = _head_center_and_radius(body_obj, arm_obj)
    skull_floor_z = head_c.z - head_r * 0.22

    def pt(x: float, y: float, z: float) -> Vector:
        return Vector((head_c.x + x * head_r, head_c.y + y * head_r, head_c.z + z * head_r))

    cd = bpy.data.curves.new("_StudioHairGuides", type="CURVE")
    cd.dimensions = "3D"
    cd.resolution_u = 1

    def add_projected(raw_pts: list[Vector], off: float = 0.011) -> None:
        proj = project_curve_onto_scalp(body_obj, raw_pts, head_c, skull_floor_z, outward_offset_m=off)
        _add_lock_spline(cd, proj)

    is_hooded = preset == "hooded_fringe"
    is_helmet_nape = preset == "helmet_nape"
    is_priestess = preset == "long_priestess"
    rear_off = 0.0015 if is_hooded else (0.004 if is_helmet_nape else (0.009 if is_priestess else 0.012))
    z_fit = 0.94 if is_hooded else 1.0

    eye_pos = body_obj.get("eye_left_pos")
    eye_z = float(eye_pos[2]) if eye_pos is not None else (head_c.z - head_r * 0.10)
    brow_z_rel = ((eye_z + 0.022) - head_c.z) / max(1e-4, head_r)
    shld_z = (
        float((arm_obj.matrix_world @ arm_obj.data.bones["UpperArm.L"].head_local).z)
        if (arm_obj is not None and "UpperArm.L" in arm_obj.data.bones)
        else (head_c.z - head_r * 1.95)
    )
    safe_drop_rel = ((shld_z + 0.032) - head_c.z) / max(1e-4, head_r)

    if is_helmet_nape:
        # 19 fine, closely-spaced, evenly tapered nape & rear-occipital locks (zero crown hair!)
        for i in range(19):
            u = (i / 18.0) * 2.0 - 1.0  # -1..+1 across rear skull below helm rim
            lat = u * 0.88
            y_back = 0.82 - abs(u) * 0.38
            u_contour = abs(u) * 0.12
            add_projected(
                [
                    pt(lat * 0.88, y_back * 0.92, 0.08 - abs(u) * 0.08),
                    pt(lat * 0.92, y_back + 0.10, -0.06 - abs(u) * 0.05),
                    pt(lat * 0.86, y_back + 0.08, -0.22 + u_contour * 0.5),
                    pt(lat * 0.78, y_back + 0.02, -0.34 + u_contour),
                ],
                off=0.0035,
            )
        # 3 neat sideburn locks per side framing the temples just in front of the ears
        for side in (-1.0, 1.0):
            for j, (y_off, z_drop) in enumerate(((-0.22, -0.22), (-0.08, -0.28), (0.06, -0.30))):
                _add_lock_spline(
                    cd,
                    _catmull_rom_resample(
                        [
                            pt(side * 0.86, y_off, 0.08 - j * 0.03),
                            pt(side * 0.90, y_off + 0.03, -0.04 - j * 0.03),
                            pt(side * 0.88, y_off + 0.05, -0.16 - j * 0.03),
                            pt(side * 0.84, y_off + 0.06, z_drop),
                        ],
                        samples=12,
                    ),
                )
    elif is_priestess:
        # 1. Soft center-parted brow bangs framing both temples (eyes 100% open & readable)
        for side in (-1.0, 1.0):
            for j in range(4):
                t = j / 3.0
                rx = side * (0.06 + t * 0.22)
                tx = side * (0.28 + t * 0.58)
                tz = brow_z_rel + 0.06 - t * 0.18
                add_projected(
                    [
                        pt(rx, -0.26 + t * 0.10, 1.04 - t * 0.08),
                        pt((rx + tx) * 0.5, -0.88 + t * 0.22, 0.78 - t * 0.10),
                        pt(tx * 0.94, -0.96 + t * 0.34, 0.36 - t * 0.12),
                        pt(tx, -0.88 + t * 0.38, tz),
                    ],
                    off=0.009,
                )
        # 2. 4 face-framing side tresses (2 per side) curving beside cheeks down above collarbone
        for side in (-1.0, 1.0):
            for j, (y_off, x_out) in enumerate(((-0.28, 0.90), (-0.06, 0.96))):
                _add_lock_spline(
                    cd,
                    _catmull_rom_resample(
                        [
                            pt(side * (0.62 + j * 0.05), y_off * 0.4, 0.84 - j * 0.04),
                            pt(side * x_out, y_off + 0.04, 0.28),
                            pt(side * (x_out + 0.06), y_off + 0.14, -0.45),
                            pt(side * (x_out + 0.10), y_off + 0.22, max(safe_drop_rel, -1.28 + j * 0.06)),
                        ],
                        samples=16,
                    ),
                )
        # 3. 15 overlapping crown-to-shoulder rear ribbons ending cleanly above mantle
        for i in range(15):
            u = (i / 14.0) * 2.0 - 1.0
            lat = u * 0.88
            drop_z = max(safe_drop_rel, -1.36 + abs(u) * 0.18)
            add_projected(
                [
                    pt(lat * 0.40, -0.34, 1.08),
                    pt(lat * 0.72, 0.12, 1.12 - abs(u) * 0.12),
                    pt(lat * 0.88, 0.72, 0.68 - abs(u) * 0.12),
                    pt(lat * 0.92, 1.04, 0.12 - abs(u) * 0.10),
                    pt(lat * 0.92, 1.08, -0.48 + abs(u) * 0.06),
                    pt(lat * 0.90, 1.02, drop_z),
                ],
                off=rear_off,
            )
        # 4. 7 lower nape filler locks
        for i in range(-3, 4):
            ox = i * 0.22
            drop_z = max(safe_drop_rel, -1.32 + abs(i) * 0.06)
            add_projected(
                [
                    pt(ox * 0.64, 0.56, 0.46),
                    pt(ox * 0.84, 0.98, 0.06),
                    pt(ox * 0.86, 1.04, -0.52),
                    pt(ox * 0.82, 0.98, drop_z),
                ],
                off=rear_off,
            )
    else:
        # 1. Layered asymmetrical bangs / fringe framing full brow width & temples
        if is_hooded:
            # 13 overlapping swept locks spanning x = -0.92..+0.92 (parted slightly off-center at x = +0.22)
            for i in range(13):
                u = (i / 12.0) * 2.0 - 1.0  # -1..+1 across full forehead & temples
                root_x = 0.18 + (u - 0.18) * 0.68
                tip_x = u * 0.92
                tip_z = brow_z_rel + (0.04 if abs(u) < 0.32 else (-0.08 if abs(u) > 0.72 else -0.01)) + ((i % 3) - 1) * 0.025
                y_mid = -0.84 + abs(u) * 0.28
                y_tip = -0.96 + abs(u) * 0.36
                add_projected(
                    [
                        pt(root_x * 0.78, -0.18 + abs(u) * 0.16, 0.98 - abs(u) * 0.10),
                        pt((root_x + tip_x) * 0.5, y_mid, 0.76 - abs(u) * 0.12),
                        pt(tip_x * 0.94, y_tip, 0.40 - abs(u) * 0.08),
                        pt(tip_x, y_tip + 0.05, tip_z),
                    ],
                    off=0.0085,
                )
        else:
            bang_len = 0.14 if preset == "short_heroic" else 0.19
            for ox, tx, tz in (
                (0.22, -0.58, bang_len - 0.04),
                (0.16, -0.34, bang_len + 0.04),
                (0.26, -0.06, bang_len + 0.08),
                (0.06, -0.74, bang_len - 0.08),
                (0.28, 0.34, bang_len + 0.02),
                (0.34, 0.62, bang_len - 0.04),
                (0.42, 0.84, bang_len - 0.12),
            ):
                add_projected(
                    [
                        pt(ox, -0.32, 1.06),
                        pt((ox + tx) * 0.5, -0.88, 0.82),
                        pt(tx * 0.94, -1.04, 0.48),
                        pt(tx, -0.96, tz),
                    ],
                    off=0.012,
                )

        # 2. Full crown-to-nape overlapping ribbons (11 locks — 100% rear dome coverage!)
        for i in range(-5, 6):
            u = i / 5.0  # -1..+1
            drop_z = -0.72 if preset == "rogue_swept" else (-0.36 if is_hooded else -0.44)
            lat = u * (0.80 if is_hooded else 0.88)
            add_projected(
                [
                    pt(lat * 0.45, -0.44, (0.98 if is_hooded else 1.06) * z_fit),
                    pt(lat * 0.70, 0.08, ((0.98 if is_hooded else 1.14) - abs(u) * 0.12) * z_fit),
                    pt(lat * 0.86, 0.66 if is_hooded else 0.72, (0.70 - abs(u) * 0.14) * z_fit),
                    pt(lat * 0.90, 0.94 if is_hooded else 1.06, (0.16 - abs(u) * 0.12) * z_fit),
                    pt(lat * 0.84, 0.92 if is_hooded else 1.04, (-0.26 + abs(u) * 0.04) * z_fit),
                    pt(lat * 0.74, 0.84 if is_hooded else 0.92, (drop_z + abs(u) * 0.10) * z_fit),
                ],
                off=rear_off,
            )

        # 3. Layered side locks framing temples cleanly (stay tucked close so ears never flare them)
        for side in (-1.0, 1.0):
            for j, (y_off, z_drop) in enumerate(((-0.26, -0.28), (-0.08, -0.38), (0.16, -0.44))):
                if is_hooded:
                    # Keep straight cheek-skimming path without projecting onto ear tips
                    _add_lock_spline(
                        cd,
                        _catmull_rom_resample(
                            [
                                pt(side * (0.58 + j * 0.04), y_off * 0.35, 0.78 - j * 0.06),
                                pt(side * 0.86, y_off + 0.04, 0.40 - j * 0.05),
                                pt(side * 0.89, y_off + 0.10, -0.02 - j * 0.06),
                                pt(side * 0.82, y_off + 0.14, z_drop),
                            ],
                            samples=14,
                        ),
                    )
                else:
                    add_projected(
                        [
                            pt(side * (0.56 + j * 0.05), y_off * 0.35, 0.84 - j * 0.08),
                            pt(side * 0.96, y_off + 0.10, 0.42 - j * 0.06),
                            pt(side * 1.04, y_off + 0.24, -0.06 - j * 0.08),
                            pt(side * 0.92, y_off + 0.32, z_drop),
                        ],
                        off=0.012,
                    )

        # 4. Lush lower nape filler locks (7 locks)
        for i in range(-3, 4):
            ox = i * 0.20 if is_hooded else i * 0.22
            add_projected(
                [
                    pt(ox * 0.64, 0.56 if is_hooded else 0.60, (0.42 if is_hooded else 0.48) * z_fit),
                    pt(ox * 0.82, 0.90 if is_hooded else 1.00, (0.04 if is_hooded else 0.08) * z_fit),
                    pt(ox * 0.80, 0.88 if is_hooded else 0.98, (-0.32 + abs(i) * 0.04) * z_fit),
                    pt(ox * 0.70, 0.78 if is_hooded else 0.84, ((-0.54 if is_hooded else -0.78) + abs(i) * 0.06) * z_fit),
                ],
                off=rear_off,
            )

    guides = bpy.data.objects.new("_StudioHairGuides", cd)
    bpy.context.scene.collection.objects.link(guides)

    profile = create_fluted_profile_curve(name="_StudioHairProfile", ridge_count=6, ridge_depth=0.26, flattening=0.56)
    ng = build_studio_hair_clumps_nodegroup(
        name="StudioHairClumps",
        profile_obj=profile,
        base_radius=0.021 if is_hooded else (0.0115 if is_helmet_nape else base_radius),
        tip_taper=1.65 if is_helmet_nape else 1.15,
        twist_radians=0.18 if is_helmet_nape else 0.38,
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

    if not is_helmet_nape:
        scalp_cap = _build_scalp_cap(body_obj, head_c, head_r)
        bpy.ops.object.select_all(action="DESELECT")
        hair_obj.select_set(True)
        scalp_cap.select_set(True)
        bpy.context.view_layer.objects.active = hair_obj
        bpy.ops.object.join()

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

    if arm_obj is not None and "Head" in arm_obj.data.bones:
        hair_obj.parent = arm_obj
        vg = hair_obj.vertex_groups.new(name="Head")
        vg.add([v.index for v in hair_obj.data.vertices], 1.0, "REPLACE")
        amod = hair_obj.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj

    return hair_obj
