"""Conformal sculpted tabletop garments with lockstep DATA_TRANSFER weight binding.

Semantic mesh names match JobTower's Paintshop MiniatureZoneCatalog:
  Armor_Tunic / Tunic_Jerkin, Legs_Trousers, Boots_Leather, BootLaces_Trim,
  Hands_Bracers / Bracers_Gloves, Belt_Pouches, BeltTrim_Buckles,
  Head_Hood / Cloak_Hood, Head_Facemask, Spaulders_Armor
"""

from __future__ import annotations

import math
from typing import Callable

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree


def _make_mat(name: str, rgba: tuple[float, float, float, float], roughness: float = 0.56) -> bpy.types.Material:
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = rgba
        bsdf.inputs["Roughness"].default_value = roughness
    return mat


def transfer_body_weights(
    garment_obj: bpy.types.Object,
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None,
    max_influences: int = 4,
) -> None:
    """Transfer normalized bone weights from body_obj so garments move in exact lockstep."""
    if arm_obj is None:
        return
    garment_obj.vertex_groups.clear()
    for vg in body_obj.vertex_groups:
        if not vg.name.startswith("Cape_") and "Socket" not in vg.name:
            garment_obj.vertex_groups.new(name=vg.name)

    dt = garment_obj.modifiers.new("WeightTransfer", "DATA_TRANSFER")
    dt.object = body_obj
    dt.use_vert_data = True
    dt.data_types_verts = {"VGROUP_WEIGHTS"}
    dt.vert_mapping = "POLYINTERP_NEAREST"

    bpy.ops.object.select_all(action="DESELECT")
    garment_obj.select_set(True)
    bpy.context.view_layer.objects.active = garment_obj
    bpy.ops.object.modifier_apply(modifier=dt.name)

    bpy.ops.object.vertex_group_limit_total(limit=max_influences)
    bpy.ops.object.vertex_group_normalize_all(lock_active=False)

    unweighted = [v.index for v in garment_obj.data.vertices if not any(g.weight > 1e-4 for g in v.groups)]
    if unweighted:
        hips_vg = garment_obj.vertex_groups.get("Hips") or garment_obj.vertex_groups.new(name="Hips")
        hips_vg.add(unweighted, 1.0, "REPLACE")

    garment_obj.parent = arm_obj
    amod = garment_obj.modifiers.new("Armature", "ARMATURE")
    amod.object = arm_obj


def _add_tube(bm: bmesh.types.BMesh, p0: Vector, p1: Vector, r: float, segs: int = 8) -> None:
    d = p1 - p0
    length = max(1e-5, d.length)
    z_ax = d / length
    ref = Vector((1.0, 0.0, 0.0)) if abs(z_ax.x) < 0.85 else Vector((0.0, 1.0, 0.0))
    x_ax = ref.cross(z_ax).normalized()
    y_ax = z_ax.cross(x_ax).normalized()
    m = Matrix.Identity(4)
    m[0][0], m[1][0], m[2][0] = x_ax.x, x_ax.y, x_ax.z
    m[0][1], m[1][1], m[2][1] = y_ax.x, y_ax.y, y_ax.z
    m[0][2], m[1][2], m[2][2] = z_ax.x, z_ax.y, z_ax.z
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segs,
        radius1=r,
        radius2=r,
        depth=length,
        matrix=Matrix.Translation((p0 + p1) * 0.5) @ m,
    )


def _add_beveled_box(bm: bmesh.types.BMesh, center: Vector, size: tuple[float, float, float], rot: Matrix | None = None, bevel: float = 0.004) -> None:
    xf = Matrix.Translation(center) @ (rot if rot is not None else Matrix.Identity(4)) @ Matrix.Diagonal((size[0], size[1], size[2], 1.0))
    res = bmesh.ops.create_cube(bm, size=1.0, matrix=xf)
    edges = list({e for v in res["verts"] for e in v.link_edges})
    bmesh.ops.bevel(bm, geom=res["verts"][:] + edges, offset=bevel, segments=2, affect="EDGES")


def extract_conformal_shell(
    body_obj: bpy.types.Object,
    name: str,
    predicate: Callable[[Vector], bool],
    offset_m: float = 0.008,
    thickness_m: float = 0.004,
    sculpt_fn: Callable[[Vector, Vector], Vector] | None = None,
    smooth_iters: int = 4,
    material: bpy.types.Material | None = None,
    arm_obj: bpy.types.Object | None = None,
    bisect_planes: list[tuple[Vector, Vector, bool, bool]] | None = None,
) -> bpy.types.Object:
    bm = bmesh.new()
    bm.from_mesh(body_obj.data)
    mw = body_obj.matrix_world
    inv_mw = mw.inverted()

    # Optional clean planar cuts BEFORE selection/offset so hems & cuffs are razor-straight
    if bisect_planes:
        for p_co, p_no, clear_outer, clear_inner in bisect_planes:
            geom_all = bm.verts[:] + bm.edges[:] + bm.faces[:]
            if not geom_all:
                break
            local_co = inv_mw @ p_co
            local_no = (inv_mw.to_3x3() @ p_no).normalized()
            bmesh.ops.bisect_plane(
                bm,
                geom=geom_all,
                dist=1e-4,
                plane_co=local_co,
                plane_no=local_no,
                clear_outer=clear_outer,
                clear_inner=clear_inner,
            )

    to_del = []
    for f in bm.faces:
        fc = mw @ f.calc_center_median()
        if not predicate(fc):
            to_del.append(f)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")

    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    bm.normal_update()

    for v in bm.verts:
        wp = mw @ v.co
        n = (mw.to_3x3() @ v.normal).normalized()
        v.co = wp + n * offset_m
        if sculpt_fn is not None:
            v.co = sculpt_fn(v.co, n)

    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)

    if smooth_iters > 0:
        sm_mod = obj.modifiers.new("SmoothBorders", "SMOOTH")
        sm_mod.factor = 0.50
        sm_mod.iterations = smooth_iters
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=sm_mod.name)

    if thickness_m > 0.0005:
        sol = obj.modifiers.new("Solidify", "SOLIDIFY")
        sol.thickness = thickness_m
        sol.offset = 1.0
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=sol.name)

    if material is not None:
        obj.data.materials.append(material)

    transfer_body_weights(obj, body_obj, arm_obj)
    return obj


def remove_covered_body_faces(body_obj: bpy.types.Object) -> int:
    """Delete strictly interior body faces occluded under tunic/trousers/boots.

    Keeps head, face, ears, neck, and hands/wrists completely intact.
    """
    bm = bmesh.new()
    bm.from_mesh(body_obj.data)
    mw = body_obj.matrix_world
    to_del = []
    for f in bm.faces:
        p = mw @ f.calc_center_median()
        in_boots = p.z <= 0.265 and abs(p.x) <= 0.19
        in_trousers = 0.30 <= p.z <= 0.72 and abs(p.x) <= 0.19
        in_tunic_core = 0.73 <= p.z <= 1.225 and abs(p.x) <= 0.205
        if in_boots or in_trousers or in_tunic_core:
            to_del.append(f)
    removed = len(to_del)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
        bm.normal_update()
        bm.to_mesh(body_obj.data)
        body_obj.data.update()
    bm.free()
    return removed


def build_tunic_jerkin(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None, name: str = "Armor_Tunic") -> bpy.types.Object:
    def pred(p: Vector) -> bool:
        # Full sleeves extending down past elbows; torso stops at z=0.785 (above crotch split)
        return 0.780 <= p.z <= 1.298 and abs(p.x) <= 0.365

    def sculpt(p: Vector, n: Vector) -> Vector:
        seam = 0.0028 * math.exp(-((abs(p.x) - 0.085) / 0.014) ** 2)
        return p + n * seam

    bisects = [
        (Vector((0.0, 0.0, 0.785)), Vector((0.0, 0.0, 1.0)), False, True),
        (Vector((0.0, 0.0, 1.295)), Vector((0.0, 0.0, 1.0)), True, False),
    ]
    tunic_obj = extract_conformal_shell(
        body_obj,
        name,
        pred,
        offset_m=0.009,
        thickness_m=0.0,
        sculpt_fn=sculpt,
        smooth_iters=4,
        material=_make_mat("StudioTunicMat", (0.28, 0.26, 0.24, 1.0), 0.54),
        arm_obj=None,
        bisect_planes=bisects,
    )

    # Append a clean flared elliptical medieval tunic skirt lofting waist (z=0.815) -> mid-thigh (z=0.615)
    bm = bmesh.new()
    bm.from_mesh(tunic_obj.data)
    sk_cols = 32
    sk_rows = 7
    sk_grid: list[list[bmesh.types.BMVert]] = []
    for r in range(sk_rows + 1):
        tv = r / sk_rows
        rx = 0.148 + tv * (0.195 - 0.148)
        ry = 0.112 + tv * (0.155 - 0.112)
        base_z = 0.815 - tv * (0.815 - 0.615)
        row_v = []
        for c in range(sk_cols):
            a = (c / sk_cols) * math.tau
            x = math.sin(a) * rx
            y = -math.cos(a) * ry - 0.004
            pleat = math.sin(a * 10.0) * 0.0055 * tv
            # Small front-center V-notch slit
            z = base_z
            if y < 0.0 and abs(x) < 0.035 and tv > 0.35:
                slit_t = (1.0 - abs(x) / 0.035) * ((tv - 0.35) / 0.65)
                z += 0.068 * slit_t
            nx = math.sin(a)
            ny = -math.cos(a)
            row_v.append(bm.verts.new(Vector((x + nx * pleat, y + ny * pleat, z))))
        sk_grid.append(row_v)
    for r in range(sk_rows):
        for c in range(sk_cols):
            cn = (c + 1) % sk_cols
            bm.faces.new((sk_grid[r][c], sk_grid[r][cn], sk_grid[r + 1][cn], sk_grid[r + 1][c]))
    bm.normal_update()
    bm.to_mesh(tunic_obj.data)
    bm.free()
    for p in tunic_obj.data.polygons:
        p.use_smooth = True

    sol = tunic_obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0045
    sol.offset = 1.0
    bpy.ops.object.select_all(action="DESELECT")
    tunic_obj.select_set(True)
    bpy.context.view_layer.objects.active = tunic_obj
    bpy.ops.object.modifier_apply(modifier=sol.name)

    transfer_body_weights(tunic_obj, body_obj, arm_obj)
    return tunic_obj


def build_trousers(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None) -> bpy.types.Object:
    def pred(p: Vector) -> bool:
        return 0.275 <= p.z <= 0.865 and abs(p.x) <= 0.21

    def sculpt(p: Vector, n: Vector) -> Vector:
        knee_dist = abs(p.z - 0.44)
        ripple = math.sin((p.z - 0.44) * 95.0) * 0.0026 * math.exp(-((knee_dist / 0.09) ** 2))
        return p + n * ripple

    bisects = [
        (Vector((0.0, 0.0, 0.28)), Vector((0.0, 0.0, 1.0)), False, True),
        (Vector((0.0, 0.0, 0.86)), Vector((0.0, 0.0, 1.0)), True, False),
    ]
    return extract_conformal_shell(
        body_obj,
        "Legs_Trousers",
        pred,
        offset_m=0.0055,
        thickness_m=0.003,
        sculpt_fn=sculpt,
        smooth_iters=3,
        material=_make_mat("StudioTrousersMat", (0.23, 0.24, 0.27, 1.0), 0.62),
        arm_obj=arm_obj,
        bisect_planes=bisects,
    )


def build_laced_boots(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    return_laces: bool = False,
):
    """Sculpted tall leather boots with watertight ankle overlap, rounded toe-box, thick soles & flush 3D laces."""
    # Shaft + cuff conformed from ankle/foot base (z=0.042 overlaps deeply into toe-box & heel) up to z=0.35
    def shaft_pred(p: Vector) -> bool:
        return 0.040 <= p.z <= 0.355 and abs(p.x) <= 0.20

    def shaft_sculpt(p: Vector, n: Vector) -> Vector:
        extra = 0.0
        if p.z > 0.295:
            extra += 0.011 * ((p.z - 0.295) / 0.055)
        return p + n * extra

    bisects = [
        (Vector((0.0, 0.0, 0.042)), Vector((0.0, 0.0, 1.0)), False, True),
        (Vector((0.0, 0.0, 0.350)), Vector((0.0, 0.0, 1.0)), True, False),
    ]
    boots_obj = extract_conformal_shell(
        body_obj,
        "Boots_Leather" if return_laces else "Boots",
        shaft_pred,
        offset_m=0.0095,
        thickness_m=0.005,
        sculpt_fn=shaft_sculpt,
        smooth_iters=5,
        material=_make_mat("StudioBootsMat", (0.24, 0.20, 0.18, 1.0), 0.48),
        arm_obj=None,
        bisect_planes=bisects,
    )

    # Append watertight leather ankle collar, rounded toe-box, heel block & treaded sole per foot
    bm_b = bmesh.new()
    bm_b.from_mesh(boots_obj.data)
    bm_l = bmesh.new()

    for sx in (-1.0, 1.0):
        pts = [
            body_obj.matrix_world @ v.co
            for v in body_obj.data.vertices
            if 0.03 <= v.co.z <= 0.095 and (v.co.x * sx) > 0.02
        ]
        cx = sum(p.x for p in pts) / len(pts) if pts else sx * 0.090
        cy = sum(p.y for p in pts) / len(pts) if pts else 0.005

        # Rounded leather vamp/toe-box seated higher to overlap seamlessly with ankle shaft
        toe_xf = Matrix.Translation((cx, cy - 0.058, 0.042)) @ Matrix.Diagonal((0.052, 0.112, 0.044, 1.0))
        bmesh.ops.create_uvsphere(bm_b, u_segments=18, v_segments=12, radius=1.0, matrix=toe_xf)

        # Tapered flat-bottomed leather sole welt + tall heel block meeting shaft overlap
        _add_beveled_box(bm_b, Vector((cx, cy - 0.054, 0.015)), (0.094, 0.218, 0.028), bevel=0.007)
        _add_beveled_box(bm_b, Vector((cx, cy + 0.022, 0.036)), (0.092, 0.078, 0.068), bevel=0.008)

        # Crisp 3D crisscross bootlaces projected flush onto straight vertical shin leather (-Y)
        z_levels = [0.140, 0.172, 0.204, 0.236, 0.268, 0.300]
        lace_half_w = 0.015

        def _shin_pt(lx: float, lz: float) -> Vector:
            probe = Vector((lx, cy - 0.068, lz))
            hit, loc, nrm, _ = boots_obj.closest_point_on_mesh(boots_obj.matrix_world.inverted() @ probe)
            if hit:
                wp = boots_obj.matrix_world @ loc
                if abs(wp.z - lz) < 0.030:
                    wn = (boots_obj.matrix_world.to_3x3() @ nrm).normalized()
                    return wp + wn * 0.0018
            return Vector((lx, cy - 0.044, lz))

        for i in range(len(z_levels) - 1):
            z0, z1 = z_levels[i], z_levels[i + 1]
            p_l0 = _shin_pt(cx - lace_half_w, z0)
            p_r0 = _shin_pt(cx + lace_half_w, z0)
            p_l1 = _shin_pt(cx - lace_half_w, z1)
            p_r1 = _shin_pt(cx + lace_half_w, z1)
            _add_tube(bm_l, p_l0, p_r1, 0.0036, segs=6)
            _add_tube(bm_l, p_r0, p_l1, 0.0036, segs=6)
            for ep in (p_l0, p_r0):
                bmesh.ops.create_uvsphere(bm_l, u_segments=8, v_segments=6, radius=0.0046, matrix=Matrix.Translation(ep))

        # Ankle buckle snapped flush against outer boot shaft via closest_point_on_mesh
        b_probe = Vector((cx + sx * 0.09, cy - 0.008, 0.112))
        b_hit, b_loc, b_nrm, _ = boots_obj.closest_point_on_mesh(boots_obj.matrix_world.inverted() @ b_probe)
        if b_hit:
            b_wp = boots_obj.matrix_world @ b_loc
            b_wn = (boots_obj.matrix_world.to_3x3() @ b_nrm).normalized()
            buckle_pos = b_wp + b_wn * 0.003
        else:
            buckle_pos = Vector((cx + sx * 0.046, cy - 0.008, 0.112))
        _add_beveled_box(bm_l, buckle_pos, (0.010, 0.024, 0.022), bevel=0.003)

    # Flatten sole bottom strictly at Z >= 0.0
    for v in bm_b.verts:
        if v.co.z < 0.0:
            v.co.z = 0.0

    bm_b.to_mesh(boots_obj.data)
    bm_b.free()
    for p in boots_obj.data.polygons:
        p.use_smooth = True
    transfer_body_weights(boots_obj, body_obj, arm_obj)

    if not return_laces:
        bm_l.free()
        return boots_obj

    laces_mesh = bpy.data.meshes.new("BootLaces_TrimMesh")
    bm_l.to_mesh(laces_mesh)
    bm_l.free()
    for p in laces_mesh.polygons:
        p.use_smooth = True
    laces_obj = bpy.data.objects.new("BootLaces_Trim", laces_mesh)
    bpy.context.scene.collection.objects.link(laces_obj)
    laces_obj.data.materials.append(_make_mat("StudioLacesMat", (0.56, 0.50, 0.40, 1.0), 0.42))
    transfer_body_weights(laces_obj, body_obj, arm_obj)
    return boots_obj, laces_obj


def build_bracers_and_gloves(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None, name: str = "Hands_Bracers") -> bpy.types.Object:
    def pred(p: Vector) -> bool:
        return abs(p.x) >= 0.27 and 0.80 <= p.z <= 1.12

    def sculpt(p: Vector, n: Vector) -> Vector:
        strap = 0.0042 if (abs(abs(p.x) - 0.31) < 0.009 or abs(abs(p.x) - 0.37) < 0.009) else 0.0
        return p + n * strap

    return extract_conformal_shell(
        body_obj,
        name,
        pred,
        offset_m=0.006,
        thickness_m=0.0032,
        sculpt_fn=sculpt,
        smooth_iters=3,
        material=_make_mat("StudioBracersMat", (0.26, 0.22, 0.19, 1.0), 0.50),
        arm_obj=arm_obj,
    )


def _add_flat_strap_strip(
    bm: bmesh.types.BMesh,
    pts: list[Vector],
    normals: list[Vector],
    width: float = 0.036,
    thickness: float = 0.007,
) -> None:
    """Extrude a clean flat leather strap ribbon along surface points & normals."""
    if len(pts) < 2:
        return
    rings = []
    n_pts = len(pts)
    for i in range(n_pts):
        p = pts[i]
        n = normals[i].normalized()
        if i == 0:
            t = (pts[1] - pts[0]).normalized()
        elif i == n_pts - 1:
            t = (pts[-1] - pts[-2]).normalized()
        else:
            t = (pts[i + 1] - pts[i - 1]).normalized()
        side = t.cross(n).normalized()
        hw = width * 0.5
        ht = thickness * 0.5
        ring = [
            bm.verts.new(p - side * hw - n * ht),
            bm.verts.new(p + side * hw - n * ht),
            bm.verts.new(p + side * hw + n * ht),
            bm.verts.new(p - side * hw + n * ht),
        ]
        rings.append(ring)
    for i in range(len(rings) - 1):
        for j in range(4):
            jn = (j + 1) % 4
            bm.faces.new((rings[i][j], rings[i][jn], rings[i + 1][jn], rings[i + 1][j]))
    bm.faces.new(rings[0][::-1])
    bm.faces.new(rings[-1])


def _build_torso_bvh(surface_obj: bpy.types.Object, z_min: float = 0.68, z_max: float = 1.28, abs_x_max: float = 0.20) -> BVHTree | None:
    """Build a torso-only world-space BVHTree so belt & baldric projections never snap onto arms."""
    deps = bpy.context.evaluated_depsgraph_get()
    ev = surface_obj.evaluated_get(deps)
    mw = ev.matrix_world
    verts: list[Vector] = []
    polys: list[tuple[int, ...]] = []
    vmap: dict[int, int] = {}
    mesh = ev.to_mesh()
    try:
        for poly in mesh.polygons:
            if len(poly.vertices) < 3:
                continue
            fc = mw @ poly.center
            if abs(fc.x) > abs_x_max or fc.z < z_min or fc.z > z_max:
                continue
            p_idx = []
            for vi in poly.vertices:
                nv = vmap.get(vi)
                if nv is None:
                    nv = len(verts)
                    vmap[vi] = nv
                    verts.append(mw @ mesh.vertices[vi].co)
                p_idx.append(nv)
            polys.append(tuple(p_idx))
    finally:
        ev.to_mesh_clear()
    if not verts or not polys:
        return None
    return BVHTree.FromPolygons(verts, polys)


def build_belt_and_pouches(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    return_trim: bool = False,
    tunic_obj: bpy.types.Object | None = None,
    include_baldric: bool = True,
    include_rope: bool = True,
    pouch_angles: tuple[float, ...] = (0.0, math.pi),
):
    """Conformal waist belt, flat cross-chest & back baldric terminating strictly at the belt, dual hip pouches, coiled rope + buckles."""
    bm = bmesh.new()
    bm_trim = bmesh.new()

    surface_obj = tunic_obj if tunic_obj is not None else body_obj
    surface_mw = surface_obj.matrix_world
    torso_bvh = _build_torso_bvh(surface_obj, z_min=0.68, z_max=1.28, abs_x_max=0.20)

    belt_z = 0.855
    belt_h = 0.044
    segs = 40

    waist_pts = [
        surface_mw @ v.co
        for v in surface_obj.data.vertices
        if abs((surface_mw @ v.co).z - belt_z) <= 0.035 and abs((surface_mw @ v.co).x) <= 0.20
    ]
    waist_cx = (sum(p.x for p in waist_pts) / len(waist_pts)) if waist_pts else 0.0
    waist_cy = (sum(p.y for p in waist_pts) / len(waist_pts)) if waist_pts else 0.0

    def _proj_radial(ang: float, z: float, off: float = 0.005) -> tuple[Vector, Vector]:
        d = Vector((math.cos(ang), math.sin(ang), 0.0)).normalized()
        if torso_bvh is not None:
            origin = Vector((waist_cx, waist_cy, z)) + d * 0.35
            loc, nrm, _fidx, _dist = torso_bvh.ray_cast(origin, -d, 0.38)
            if loc is not None and nrm is not None:
                n_out = nrm.normalized()
                if n_out.dot(d) < 0.0:
                    n_out = -n_out
                return loc + n_out * off, n_out
            loc2, nrm2, _fidx2, _d2 = torso_bvh.find_nearest(Vector((waist_cx, waist_cy, z)) + d * 0.14)
            if loc2 is not None and nrm2 is not None:
                n_out = nrm2.normalized()
                if n_out.dot(d) < 0.0:
                    n_out = -n_out
                return loc2 + n_out * off, n_out
        return Vector((waist_cx + d.x * 0.142, waist_cy + d.y * 0.110, z)), d

    ring_bot = []
    ring_top = []
    ring_mid_pts: list[Vector] = []
    ring_mid_nrms: list[Vector] = []
    for i in range(segs):
        a = (i / segs) * math.tau
        pb, _ = _proj_radial(a, belt_z - belt_h * 0.5, off=0.003)
        pt, _ = _proj_radial(a, belt_z + belt_h * 0.5, off=0.003)
        pm, nm = _proj_radial(a, belt_z, off=0.003)
        ring_bot.append(bm.verts.new(pb))
        ring_top.append(bm.verts.new(pt))
        ring_mid_pts.append(pm)
        ring_mid_nrms.append(nm)
    for i in range(segs):
        j = (i + 1) % segs
        bm.faces.new((ring_bot[i], ring_bot[j], ring_top[j], ring_top[i]))

    # Contoured flat wide leather baldric wrapping over chest AND back, strictly terminating at belt_z
    def _proj_torso(px: float, py_sign: float, pz: float, off: float = 0.011) -> tuple[Vector, Vector]:
        if torso_bvh is not None:
            origin = Vector((px, waist_cy + py_sign * 0.36, pz))
            direction = Vector((0.0, -py_sign, 0.0))
            loc, nrm, _fidx, _dist = torso_bvh.ray_cast(origin, direction, 0.42)
            if loc is not None and nrm is not None:
                n_out = nrm.normalized()
                if n_out.y * py_sign < 0.0:
                    n_out = -n_out
                return loc + n_out * off, n_out
            loc2, nrm2, _fidx2, _d2 = torso_bvh.find_nearest(Vector((px, waist_cy + py_sign * 0.12, pz)))
            if loc2 is not None and nrm2 is not None:
                n_out = nrm2.normalized()
                if n_out.y * py_sign < 0.0:
                    n_out = -n_out
                return loc2 + n_out * off, n_out
        return Vector((px, waist_cy + py_sign * 0.11, pz)), Vector((0.0, py_sign, 0.0))

    if include_baldric:
        front_pts, front_nrms = [], []
        for k in range(12):
            t = k / 11.0
            px = (waist_cx - 0.105) + t * 0.215
            pz = 1.205 - t * (1.205 - belt_z)
            wp, wn = _proj_torso(px, -1.0, pz, off=0.011)
            front_pts.append(wp)
            front_nrms.append(wn)
        _add_flat_strap_strip(bm, front_pts, front_nrms, width=0.032, thickness=0.006)

        back_pts, back_nrms = [], []
        for k in range(12):
            t = k / 11.0
            px = (waist_cx - 0.105) + t * 0.215
            pz = 1.205 - t * (1.205 - belt_z)
            wp, wn = _proj_torso(px, 1.0, pz, off=0.011)
            back_pts.append(wp)
            back_nrms.append(wn)
        _add_flat_strap_strip(bm, back_pts, back_nrms, width=0.032, thickness=0.006)

        clasp_pt = front_pts[len(front_pts) // 2]
        clasp_nrm = front_nrms[len(front_nrms) // 2]
        _add_beveled_box(bm_trim, clasp_pt + clasp_nrm * 0.005, (0.040, 0.011, 0.036), bevel=0.003)

    # Beveled front buckle anchored directly to front belt ring point (-pi/2)
    bkl_pt, bkl_nrm = _proj_radial(-math.pi * 0.5, belt_z, off=0.013)
    _add_beveled_box(bm_trim, bkl_pt + bkl_nrm * 0.004, (0.056, 0.018, 0.052), bevel=0.005)

    # Dual hip pouches + metal flap clasps anchored cleanly onto outer belt ring points
    for ang in pouch_angles:
        hp_pt, hp_nrm = _proj_radial(ang, belt_z - 0.048, off=0.006)
        _add_beveled_box(bm, hp_pt + hp_nrm * 0.008, (0.038, 0.062, 0.064), bevel=0.008)
        _add_beveled_box(bm_trim, hp_pt + hp_nrm * 0.026 + Vector((0.0, 0.0, 0.016)), (0.010, 0.016, 0.016), bevel=0.002)

    if include_rope:
        # Coiled grappling rope at right-rear hip anchored onto belt ring
        rope_base, rope_nrm = _proj_radial(math.radians(150.0), belt_z - 0.040, off=0.014)
        rope_c = rope_base + rope_nrm * 0.008
        for k in range(3):
            off = (k - 1) * 0.009
            segs_r = 20
            prev_p = None
            for i in range(segs_r + 1):
                a = (i / segs_r) * math.tau
                p = rope_c + Vector((off, math.cos(a) * 0.040, math.sin(a) * 0.040))
                if prev_p is not None:
                    _add_tube(bm, prev_p, p, 0.006, segs=6)
                prev_p = p

    mesh = bpy.data.meshes.new("Belt_PouchesMesh" if return_trim else "Belt_GearMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new("Belt_Pouches" if return_trim else "Belt_Gear", mesh)
    bpy.context.scene.collection.objects.link(obj)
    sol = obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.006
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=sol.name)

    obj.data.materials.append(_make_mat("StudioBeltMat", (0.30, 0.25, 0.20, 1.0), 0.44))
    transfer_body_weights(obj, body_obj, arm_obj)

    if not return_trim:
        bm_trim.free()
        return obj

    trim_mesh = bpy.data.meshes.new("BeltTrim_BucklesMesh")
    bm_trim.to_mesh(trim_mesh)
    bm_trim.free()
    for p in trim_mesh.polygons:
        p.use_smooth = True
    trim_obj = bpy.data.objects.new("BeltTrim_Buckles", trim_mesh)
    bpy.context.scene.collection.objects.link(trim_obj)
    trim_obj.data.materials.append(_make_mat("StudioTrimMetalMat", (0.68, 0.60, 0.42, 1.0), 0.28))
    transfer_body_weights(trim_obj, body_obj, arm_obj)
    return obj, trim_obj


def build_hood_cowl(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    pulled_up: bool = False,
    name: str = "Head_Hood",
) -> bpy.types.Object:
    """Sculpted medieval Thief hood (pulled up over crown with arched canopy, peaked brow,
    rolled rim, radial folds, drooping tail & shoulder mantle) or folded neck cowl."""
    if not pulled_up:
        def pred(p: Vector) -> bool:
            return 1.21 <= p.z <= 1.335 and abs(p.x) <= 0.21

        def sculpt(p: Vector, n: Vector) -> Vector:
            ang = math.atan2(p.x, p.y)
            fold = math.sin(ang * 7.0 + p.z * 24.0) * 0.0055
            return p + n * fold

        return extract_conformal_shell(
            body_obj,
            name,
            pred,
            offset_m=0.015,
            thickness_m=0.006,
            sculpt_fn=sculpt,
            smooth_iters=5,
            material=_make_mat("StudioHoodMat", (0.24, 0.27, 0.31, 1.0), 0.60),
            arm_obj=arm_obj,
        )

    # Measure head center from armature or body vertices
    head_c = Vector((0.0, 0.006, 1.405))
    head_r = 0.095
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        hb = arm_obj.data.bones["Head"]
        head_c = arm_obj.matrix_world @ ((hb.head_local + hb.tail_local) * 0.5)
        head_c.y += 0.006
        head_r = max(0.088, (hb.tail_local - hb.head_local).length * 0.54)

    bm = bmesh.new()
    # Profile from front brow rim (v=0) arching back over crown to drooping pointed tail (v=1)
    # u in [-1, 1] sweeps around the left-top-right arch from left jaw/shoulder to right jaw/shoulder
    cols = 28
    rows = 18
    grid: list[list[bmesh.types.BMVert]] = []
    vert_v: list[float] = []
    vert_z: list[float] = []

    for r in range(rows + 1):
        v = r / rows  # 0 = front face opening rim, 1 = rear drooping tail tip
        row_v = []
        # Taper cross-section smoothly into a pointed medieval hood tail behind the head
        tail_t = max(0.0, (v - 0.55) / 0.45)
        open_scale = 1.0 - (tail_t ** 1.35) * 0.90
        arch_rx = (head_r + 0.032) * open_scale + 0.006
        arch_rz = (head_r + 0.044) * (1.0 - tail_t * 0.78)
        center_y = head_c.y - 0.092 + v * 0.305
        center_z = head_c.z - 0.002 + math.sin(v * math.pi * 0.72) * 0.026 - (tail_t ** 1.6) * 0.140
        for c in range(cols + 1):
            u = (c / cols) * 2.0 - 1.0  # -1..+1
            max_ang = math.radians(104.0 - tail_t * 18.0)
            ang = u * max_ang
            x = math.sin(ang) * arch_rx
            z = center_z + math.cos(ang) * arch_rz
            y = center_y

            # Peaked brow overhang at top-center of front opening
            if v < 0.28:
                rim_t = 1.0 - v / 0.28
                brow_peak = math.exp(-((u / 0.34) ** 2))
                y -= brow_peak * 0.028 * rim_t
                z += brow_peak * 0.014 * rim_t
                # Thick rolled front lip
                roll = math.sin(rim_t * math.pi) * 0.009
                x += math.sin(ang) * roll
                z += math.cos(ang) * roll

            # Tuck lower cheek edges gently inward to frame face like a real medieval rogue hood
            if abs(u) > 0.72 and v < 0.65:
                flare_t = (abs(u) - 0.72) / 0.28
                x *= (1.0 - 0.14 * flare_t)
                z -= 0.068 * flare_t
                y += 0.014 * flare_t

            # Deep sculpted radial cloth folds radiating back toward the tail
            fold = math.sin(u * math.pi * 5.0 + v * 2.4) * (0.0040 + 0.0060 * v * (1.0 - tail_t))
            x += math.sin(ang) * fold
            z += math.cos(ang) * fold * 0.85

            # Guarantee clearance over rear/crown so ZERO hair pokes out
            if 0.18 <= v < 0.80:
                rel = Vector((x, y, z)) - head_c
                min_clear = head_r + 0.032
                if rel.length < min_clear and rel.length > 1e-4:
                    pushed = head_c + rel.normalized() * min_clear
                    x, y, z = pushed.x, pushed.y, pushed.z

            row_v.append(bm.verts.new(Vector((x, y, z))))
            vert_v.append(v)
            vert_z.append(z)
        grid.append(row_v)

    for r in range(rows):
        for c in range(cols):
            bm.faces.new((grid[r][c], grid[r][c + 1], grid[r + 1][c + 1], grid[r + 1][c]))

    bm.normal_update()
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)

    # Extract true conformal shoulder capelet directly from body_obj (replaces conical funnel)
    def capelet_pred(p: Vector) -> bool:
        return 1.175 <= p.z <= 1.298 and abs(p.x) <= 0.215

    def capelet_sculpt(p: Vector, n: Vector) -> Vector:
        fold = math.sin(math.atan2(p.x, p.y) * 8.0 + p.z * 20.0) * 0.0032
        return p + n * fold

    capelet = extract_conformal_shell(
        body_obj,
        f"_{name}_Capelet",
        capelet_pred,
        offset_m=0.015,
        thickness_m=0.0,
        sculpt_fn=capelet_sculpt,
        smooth_iters=4,
        material=None,
        arm_obj=None,
        bisect_planes=[
            (Vector((0.0, 0.0, 1.18)), Vector((0.0, 0.0, 1.0)), False, True),
            (Vector((0.0, 0.0, 1.295)), Vector((0.0, 0.0, 1.0)), True, False),
        ],
    )

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    capelet.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.join()

    sm = obj.modifiers.new("SmoothHood", "SMOOTH")
    sm.factor = 0.45
    sm.iterations = 3
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=sm.name)

    sol = obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0065
    sol.offset = 1.0
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=sol.name)

    obj.data.materials.append(_make_mat("StudioHoodMat", (0.24, 0.27, 0.31, 1.0), 0.60))

    if arm_obj is not None and "Head" in arm_obj.data.bones:
        vg_head = obj.vertex_groups.new(name="Head")
        vg_chest = obj.vertex_groups.new(name="UpperChest")
        z_low = 1.27
        z_high = 1.32
        for vi, v in enumerate(obj.data.vertices):
            wz = v.co.z
            if wz >= z_high:
                vg_head.add([vi], 1.0, "REPLACE")
            elif wz <= z_low:
                vg_chest.add([vi], 1.0, "REPLACE")
            else:
                t = (wz - z_low) / max(1e-4, z_high - z_low)
                vg_head.add([vi], t, "REPLACE")
                vg_chest.add([vi], 1.0 - t, "REPLACE")
        obj.parent = arm_obj
        amod = obj.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj

    return obj


def build_rogue_facemask(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
) -> bpy.types.Object:
    """Face-conformed sculpted folded cloth half-mask (snug via closest_point_on_mesh + smooth)."""
    head_pts = [body_obj.matrix_world @ v.co for v in body_obj.data.vertices if v.co.z >= 1.30]
    hc_x = sum(p.x for p in head_pts) / len(head_pts) if head_pts else 0.0
    hc_y = sum(p.y for p in head_pts) / len(head_pts) if head_pts else 0.0
    nose_z = 1.350
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        hb = arm_obj.data.bones["Head"]
        nose_z = (hb.head_local.z + hb.tail_local.z) * 0.5 - 0.048

    body_inv = body_obj.matrix_world.inverted()
    body_mw = body_obj.matrix_world
    nmat = body_mw.to_3x3()

    bm = bmesh.new()
    cols = 20
    rows = 8
    grid = []
    for r in range(rows + 1):
        v = r / rows
        row_v = []
        for c in range(cols + 1):
            u = (c / cols) * 2.0 - 1.0
            ang = u * math.radians(82.0)
            top_z = nose_z + 0.008 * (1.0 - abs(u) * 0.65)
            bot_z = nose_z - 0.095 - 0.018 * (1.0 - abs(u))
            z = top_z + (bot_z - top_z) * v
            ray_dir = Vector((math.sin(ang), -math.cos(ang), 0.0)).normalized()
            probe = Vector((hc_x, hc_y, z)) + ray_dir * 0.20
            hit, loc, nrm, _ = body_obj.closest_point_on_mesh(body_inv @ probe)
            if hit:
                wp = body_mw @ loc
                wn = (nmat @ nrm).normalized()
                pt = wp + wn * 0.0048
            else:
                pt = Vector((hc_x + math.sin(ang) * 0.068, hc_y - math.cos(ang) * 0.088, z))
            row_v.append(bm.verts.new(pt))
        grid.append(row_v)
    for r in range(rows):
        for c in range(cols):
            bm.faces.new((grid[r][c], grid[r][c + 1], grid[r + 1][c + 1], grid[r + 1][c]))

    mesh = bpy.data.meshes.new("Head_FacemaskMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new("Head_Facemask", mesh)
    bpy.context.scene.collection.objects.link(obj)

    # Smooth 6 iterations so cloth spans cleanly over nose/chin with ZERO lip imprint
    sm = obj.modifiers.new("SmoothMask", "SMOOTH")
    sm.factor = 0.65
    sm.iterations = 6
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=sm.name)

    # Add subtle horizontal cloth pleats after smoothing
    bm_p = bmesh.new()
    bm_p.from_mesh(obj.data)
    bm_p.normal_update()
    for vert in bm_p.verts:
        pleat = math.sin(vert.co.z * 145.0) * 0.0018
        vert.co += vert.normal * (0.002 + pleat)
    bm_p.to_mesh(obj.data)
    bm_p.free()

    sol = obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0032
    sol.offset = 1.0
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=sol.name)

    obj.data.materials.append(_make_mat("StudioMaskMat", (0.18, 0.19, 0.22, 1.0), 0.58))
    transfer_body_weights(obj, body_obj, arm_obj)
    return obj


def build_rogue_spaulders(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
) -> bpy.types.Object:
    """Layered leather-plate shoulder guards conformed cleanly over deltoids."""
    def pred(p: Vector) -> bool:
        return 1.19 <= p.z <= 1.285 and 0.115 <= abs(p.x) <= 0.235

    def sculpt(p: Vector, n: Vector) -> Vector:
        # Subtle layered plate ridge
        ridge = 0.0055 if (1.225 <= p.z <= 1.242) else 0.0
        return p + n * ridge

    return extract_conformal_shell(
        body_obj,
        "Spaulders_Armor",
        pred,
        offset_m=0.013,
        thickness_m=0.0055,
        sculpt_fn=sculpt,
        smooth_iters=4,
        material=_make_mat("StudioSpaulderMat", (0.28, 0.25, 0.23, 1.0), 0.44),
        arm_obj=arm_obj,
    )
