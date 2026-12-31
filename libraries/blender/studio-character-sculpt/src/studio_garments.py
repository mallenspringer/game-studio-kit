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
) -> bpy.types.Object:
    bm = bmesh.new()
    bm.from_mesh(body_obj.data)
    mw = body_obj.matrix_world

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
        sm_mod.factor = 0.55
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


def build_tunic_jerkin(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None, name: str = "Armor_Tunic") -> bpy.types.Object:
    def pred(p: Vector) -> bool:
        return 0.72 <= p.z <= 1.29 and abs(p.x) <= 0.24

    def sculpt(p: Vector, n: Vector) -> Vector:
        pleat = 0.0
        if p.z < 0.88:
            t = (0.88 - p.z) / 0.16
            pleat = math.sin(math.atan2(p.x, p.y) * 9.0) * 0.0065 * t + t * 0.012
        seam = 0.003 * math.exp(-((abs(p.x) - 0.085) / 0.014) ** 2)
        return p + n * (pleat + seam)

    return extract_conformal_shell(
        body_obj,
        name,
        pred,
        offset_m=0.009,
        thickness_m=0.0045,
        sculpt_fn=sculpt,
        smooth_iters=4,
        material=_make_mat("StudioTunicMat", (0.28, 0.26, 0.24, 1.0), 0.54),
        arm_obj=arm_obj,
    )


def build_trousers(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None) -> bpy.types.Object:
    def pred(p: Vector) -> bool:
        return 0.26 <= p.z <= 0.84 and abs(p.x) <= 0.20

    def sculpt(p: Vector, n: Vector) -> Vector:
        knee_dist = abs(p.z - 0.44)
        ripple = math.sin((p.z - 0.44) * 95.0) * 0.0028 * math.exp(-((knee_dist / 0.09) ** 2))
        return p + n * ripple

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
    )


def build_laced_boots(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    return_laces: bool = False,
):
    """Sculpted tall leather boots with rounded toe-box + thick soles + separate crisp 3D laces."""
    # Shaft + cuff conformed from calf/ankle (keep bare toes OUT of shell copy!)
    def shaft_pred(p: Vector) -> bool:
        return 0.065 <= p.z <= 0.34 and abs(p.x) <= 0.19

    def shaft_sculpt(p: Vector, n: Vector) -> Vector:
        extra = 0.0
        if p.z > 0.285:
            extra += 0.011 * ((p.z - 0.285) / 0.055)
        return p + n * extra

    boots_obj = extract_conformal_shell(
        body_obj,
        "Boots_Leather" if return_laces else "Boots",
        shaft_pred,
        offset_m=0.0085,
        thickness_m=0.0045,
        sculpt_fn=shaft_sculpt,
        smooth_iters=5,
        material=_make_mat("StudioBootsMat", (0.24, 0.20, 0.18, 1.0), 0.48),
        arm_obj=None,
    )

    # Append clean rounded leather toe-box + thick heel & treaded sole per foot (NO bare toes!)
    bm_b = bmesh.new()
    bm_b.from_mesh(boots_obj.data)
    bm_l = bmesh.new()

    for sx in (-1.0, 1.0):
        # Measure actual ankle centroid X/Y from body vertices in [0.04..0.10]
        pts = [
            body_obj.matrix_world @ v.co
            for v in body_obj.data.vertices
            if 0.03 <= v.co.z <= 0.095 and (v.co.x * sx) > 0.02
        ]
        cx = sum(p.x for p in pts) / len(pts) if pts else sx * 0.090
        cy = sum(p.y for p in pts) / len(pts) if pts else 0.005

        # Rounded leather vamp/toe-box seated tightly onto sole
        toe_xf = Matrix.Translation((cx, cy - 0.064, 0.033)) @ Matrix.Diagonal((0.048, 0.106, 0.034, 1.0))
        bmesh.ops.create_uvsphere(bm_b, u_segments=18, v_segments=12, radius=1.0, matrix=toe_xf)

        # Tapered flat-bottomed leather sole welt + heel block
        _add_beveled_box(bm_b, Vector((cx, cy - 0.056, 0.014)), (0.090, 0.214, 0.026), bevel=0.007)
        _add_beveled_box(bm_b, Vector((cx, cy + 0.026, 0.020)), (0.086, 0.068, 0.036), bevel=0.005)

        # Crisp 3D crisscross bootlaces projected flush onto actual shin leather surface (-Y)
        z_levels = [0.095, 0.130, 0.165, 0.200, 0.235, 0.270]
        lace_half_w = 0.016
        body_inv = body_obj.matrix_world.inverted()
        body_mw = body_obj.matrix_world

        def _shin_pt(lx: float, lz: float) -> Vector:
            # Query boots_obj closely in front of the shin so laces snap flush onto leather
            probe = Vector((lx, cy - 0.09, lz))
            hit, loc, nrm, _ = boots_obj.closest_point_on_mesh(boots_obj.matrix_world.inverted() @ probe)
            if hit:
                wp = boots_obj.matrix_world @ loc
                if abs(wp.z - lz) < 0.035:
                    wn = (boots_obj.matrix_world.to_3x3() @ nrm).normalized()
                    return wp + wn * 0.0025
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
                bmesh.ops.create_uvsphere(bm_l, u_segments=8, v_segments=6, radius=0.0048, matrix=Matrix.Translation(ep))
        # Ankle strap & buckle
        _add_beveled_box(bm_l, Vector((cx + sx * 0.048, cy - 0.006, 0.105)), (0.012, 0.024, 0.024), bevel=0.003)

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


def build_belt_and_pouches(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    return_trim: bool = False,
):
    """Waist belt, cross-chest baldric strap, dual hip pouches, coiled rope + separate buckles."""
    bm = bmesh.new()
    bm_trim = bmesh.new()

    belt_z = 0.855
    belt_h = 0.046
    segs = 36
    rx, ry = 0.142, 0.108

    ring_bot = []
    ring_top = []
    for i in range(segs):
        a = (i / segs) * math.tau
        x = math.cos(a) * rx
        y = math.sin(a) * ry - 0.006
        ring_bot.append(bm.verts.new(Vector((x, y, belt_z - belt_h * 0.5))))
        ring_top.append(bm.verts.new(Vector((x, y, belt_z + belt_h * 0.5))))
    for i in range(segs):
        j = (i + 1) % segs
        bm.faces.new((ring_bot[i], ring_bot[j], ring_top[j], ring_top[i]))

    # Cross-chest baldric strap projected snugly across torso surface
    body_inv = body_obj.matrix_world.inverted()
    body_mw = body_obj.matrix_world
    strap_pts = []
    for k in range(10):
        t = k / 9.0
        px = -0.095 + t * 0.210
        pz = 1.24 - t * (1.24 - belt_z)
        probe = Vector((px, -0.26, pz))
        hit, loc, nrm, _ = body_obj.closest_point_on_mesh(body_inv @ probe)
        if hit:
            wp = body_mw @ loc
            wn = (body_mw.to_3x3() @ nrm).normalized()
            strap_pts.append(wp + wn * 0.0155)
        else:
            strap_pts.append(Vector((px, -0.105, pz)))
    for k in range(len(strap_pts) - 1):
        _add_tube(bm, strap_pts[k], strap_pts[k + 1], 0.015, segs=8)
    clasp_pt = strap_pts[len(strap_pts) // 2]
    _add_beveled_box(bm_trim, clasp_pt + Vector((0.0, -0.008, 0.0)), (0.042, 0.018, 0.040), bevel=0.004)

    # Beveled front buckle
    _add_beveled_box(bm_trim, Vector((0.0, -ry - 0.014, belt_z)), (0.060, 0.022, 0.056), bevel=0.005)

    # Dual hip pouches + metal flap clasps
    for sx in (-1.0, 1.0):
        _add_beveled_box(bm, Vector((sx * (rx + 0.020), 0.005, belt_z - 0.055)), (0.046, 0.072, 0.074), bevel=0.008)
        _add_beveled_box(bm_trim, Vector((sx * (rx + 0.044), 0.005, belt_z - 0.038)), (0.010, 0.018, 0.018), bevel=0.002)

    # Coiled grappling rope at right-rear hip
    rope_c = Vector((-rx - 0.015, 0.065, belt_z - 0.045))
    for k in range(3):
        off = k * 0.010
        segs_r = 20
        prev_p = None
        for i in range(segs_r + 1):
            a = (i / segs_r) * math.tau
            p = rope_c + Vector((off, math.cos(a) * 0.044, math.sin(a) * 0.044))
            if prev_p is not None:
                _add_tube(bm, prev_p, p, 0.0065, segs=6)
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
    def pred(p: Vector) -> bool:
        if pulled_up:
            return p.z >= 1.21 and (p.y > -0.02 or p.z > 1.46 or abs(p.x) > 0.075)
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


def build_rogue_facemask(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
) -> bpy.types.Object:
    """Sleek sculpted folded cloth bandana/half-mask across nose bridge & jaw (ZERO lip imprint)."""
    # Compute head center from actual body height / vertices in face region
    head_pts = [body_obj.matrix_world @ v.co for v in body_obj.data.vertices if v.co.z >= 1.30]
    hc_y = sum(p.y for p in head_pts) / len(head_pts) if head_pts else 0.0
    nose_z = 1.350
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        hb = arm_obj.data.bones["Head"]
        nose_z = (hb.head_local.z + hb.tail_local.z) * 0.5 - 0.056

    bm = bmesh.new()
    cols = 18
    rows = 7
    grid = []
    for r in range(rows + 1):
        v = r / rows
        row_v = []
        for c in range(cols + 1):
            u = (c / cols) * 2.0 - 1.0
            ang = u * math.radians(74.0)
            rx = 0.068 + v * 0.007
            ry = 0.088 + math.cos(u * math.pi * 0.5) * 0.014
            x = math.sin(ang) * rx
            y = hc_y - math.cos(ang) * ry
            top_z = nose_z + 0.006 * (1.0 - abs(u))
            bot_z = nose_z - 0.090 - 0.020 * (1.0 - abs(u))
            z = top_z + (bot_z - top_z) * v
            pleat = math.sin(v * math.pi * 3.5 + abs(u) * 2.0) * 0.0026 * math.cos(u * math.pi * 0.45)
            row_v.append(bm.verts.new(Vector((x, y - pleat, z))))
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
    sol = obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0038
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
