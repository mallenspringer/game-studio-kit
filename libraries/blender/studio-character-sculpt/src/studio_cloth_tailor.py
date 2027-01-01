"""Headless Blender 5.2 cloth sewing & tailored garment library (Character Pipeline v3).

Replaces parametric sine-wave shells with:
  - Continuous 2-panel medieval chaperon hood+capelet (`use_sewing=True`, zero neck gap)
  - Sewn cloth bandana half-mask wrapping snugly around nose, jaw & nape (zero mustache!)
  - Razor-clean forearm-axis bisected tunic sleeves & skin-tight leather gloves
  - Zero-overlap spaulders projected directly onto the frozen sewn hood mantle
  - Tall laced leather boots built cleanly over MPFB2's artist-modeled `shoes03.mhclo`
"""

from __future__ import annotations

import math
from typing import Callable

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from studio_garments import (
    _add_beveled_box,
    _add_tube,
    _make_mat,
    extract_conformal_shell,
    transfer_body_weights,
)


def _create_collision_proxy(
    objs: list[bpy.types.Object],
    name: str = "_ClothCollisionProxy",
    thickness_outer: float = 0.0055,
) -> bpy.types.Object:
    """Duplicate target meshes into a single static collision proxy for headless cloth sim."""
    copies: list[bpy.types.Object] = []
    for o in objs:
        if o is None or o.type != "MESH":
            continue
        cp = o.copy()
        cp.data = o.data.copy()
        cp.modifiers.clear()
        cp.parent = None
        cp.matrix_world = o.matrix_world.copy()
        bpy.context.scene.collection.objects.link(cp)
        copies.append(cp)

    if len(copies) == 1:
        proxy = copies[0]
        proxy.name = name
    else:
        bpy.ops.object.select_all(action="DESELECT")
        for c in copies:
            c.select_set(True)
        bpy.context.view_layer.objects.active = copies[0]
        bpy.ops.object.join()
        proxy = bpy.context.view_layer.objects.active
        proxy.name = name

    col = proxy.modifiers.new("Collision", "COLLISION")
    col.settings.thickness_outer = thickness_outer
    col.settings.thickness_inner = 0.002
    col.settings.damping = 0.45
    return proxy


def _remove_obj_and_data(obj: bpy.types.Object | None) -> None:
    if obj is None:
        return
    data = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if isinstance(data, bpy.types.Mesh) and data.users == 0:
        bpy.data.meshes.remove(data, do_unlink=True)


def _run_cloth_sim(
    garment_obj: bpy.types.Object,
    proxy_obj: bpy.types.Object,
    frames: int = 34,
    sewing_force_max: float = 14.0,
    mass: float = 0.35,
    tension_stiffness: float = 18.0,
    bending_stiffness: float = 1.2,
    pin_vg_name: str | None = None,
    gravity: float = 0.65,
) -> None:
    scene = bpy.context.scene
    prev_start, prev_end, prev_cur = scene.frame_start, scene.frame_end, scene.frame_current
    prev_grav = scene.gravity.copy()

    scene.gravity = Vector((0.0, 0.0, -9.81 * gravity))
    scene.frame_start = 1
    scene.frame_end = frames

    mod = garment_obj.modifiers.new("Cloth", "CLOTH")
    st = mod.settings
    st.quality = 6
    st.mass = mass
    st.tension_stiffness = tension_stiffness
    st.compression_stiffness = tension_stiffness * 0.6
    st.bending_stiffness = bending_stiffness
    st.use_sewing_springs = True
    st.sewing_force_max = sewing_force_max
    if pin_vg_name and garment_obj.vertex_groups.get(pin_vg_name):
        st.vertex_group_mass = pin_vg_name
        st.pin_stiffness = 1.5

    cs = mod.collision_settings
    cs.use_collision = True
    cs.distance_min = 0.0045
    cs.use_self_collision = True
    cs.self_distance_min = 0.004

    for f in range(1, frames + 1):
        scene.frame_set(f)

    bpy.context.view_layer.update()
    bpy.ops.object.select_all(action="DESELECT")
    garment_obj.select_set(True)
    bpy.context.view_layer.objects.active = garment_obj
    bpy.ops.object.modifier_apply(modifier=mod.name)

    scene.gravity = prev_grav
    scene.frame_start, scene.frame_end, scene.frame_current = prev_start, prev_end, prev_cur
    _remove_obj_and_data(proxy_obj)


def _head_metrics(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None) -> tuple[Vector, float]:
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        hb = arm_obj.data.bones["Head"]
        hc = arm_obj.matrix_world @ ((hb.head_local + hb.tail_local) * 0.5)
        h_len = (hb.tail_local - hb.head_local).length
        return Vector((hc.x, hc.y + 0.005, hc.z + h_len * 0.06)), max(0.088, h_len * 0.58)
    zs = [v.co.z for v in body_obj.data.vertices]
    zmax = max(zs) if zs else 1.52
    return Vector((0.0, 0.005, zmax - 0.115)), 0.095


def _build_region_bvh(
    surface_obj: bpy.types.Object,
    z_min: float,
    z_max: float,
    abs_x_max: float,
) -> BVHTree | None:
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


def sew_medieval_hood_capelet(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    tunic_obj: bpy.types.Object | None = None,
    name: str = "Cloak_Hood",
) -> bpy.types.Object:
    """Build a smooth, continuous Catmull-Clark sculpted medieval chaperon (hood + neck + capelet).

    Replaces the crumpling CLOTH sewing sim on the tight head hood with a single unbroken
    manifold mesh projected cleanly over the head, neck, and shoulders (zero ragged edges,
    zero cheek crumples, zero neck gap).
    """
    head_c, head_r = _head_metrics(body_obj, arm_obj)
    neck_z = arm_obj.data.bones["Neck"].head_local.z if (arm_obj and "Neck" in arm_obj.data.bones) else (head_c.z - head_r * 1.35)
    shld_z = neck_z - 0.105
    surf_obj = tunic_obj if tunic_obj is not None else body_obj
    shld_bvh = _build_region_bvh(surf_obj, z_min=1.05, z_max=1.32, abs_x_max=0.25)

    # 1) Sculpted hood canopy + drooping pointed tail (u: left..crown..right arch, v: brow rim..tail tip)
    bm = bmesh.new()
    cols = 24
    rows = 14
    hood_grid: list[list[bmesh.types.BMVert]] = []
    min_crown_r = head_r + 0.025

    for r in range(rows + 1):
        v = r / rows
        tail_t = max(0.0, (v - 0.56) / 0.44)
        open_scale = 1.0 - (tail_t ** 1.25) * 0.88
        rx = (head_r + 0.020) * open_scale + 0.006
        rz = (head_r + 0.036) * (1.0 - tail_t * 0.72)
        cy = head_c.y - 0.082 + v * 0.275
        cz = head_c.z + 0.006 + math.sin(v * math.pi * 0.75) * 0.020 - (tail_t ** 1.55) * 0.130
        row_v = []
        for c in range(cols + 1):
            u = (c / cols) * 2.0 - 1.0
            max_ang = math.radians(102.0 - tail_t * 14.0)
            ang = u * max_ang
            x = head_c.x + math.sin(ang) * rx
            z = cz + math.cos(ang) * rz
            y = cy

            # Soft rolled brow rim & subtle forward peak at top-center
            if v < 0.24:
                rim_t = 1.0 - v / 0.24
                peak = math.exp(-((u / 0.36) ** 2))
                y -= peak * 0.022 * rim_t
                z += peak * 0.011 * rim_t
                roll = math.sin(rim_t * math.pi) * 0.0065
                x += math.sin(ang) * roll
                z += math.cos(ang) * roll

            # Gentle organic radial drapery folds toward the tail
            fold = math.sin(u * math.pi * 3.0 + v * 2.0) * (0.0020 + 0.0042 * v * (1.0 - tail_t))
            x += math.sin(ang) * fold
            z += math.cos(ang) * fold * 0.80

            # Pull lower cheek edge smoothly inward toward neck (no flaring wings)
            if abs(u) > 0.72 and v < 0.72:
                ft = (abs(u) - 0.72) / 0.28
                x = head_c.x + (x - head_c.x) * (1.0 - 0.14 * ft)
                z -= 0.045 * ft
                y += 0.012 * ft

            # Guarantee smooth crown clearance over hair/scalp while keeping forehead opening readable
            if 0.16 <= v < 0.82:
                rel = Vector((x, y, z)) - head_c
                if rel.length > 1e-4 and rel.length < min_crown_r:
                    p = head_c + rel.normalized() * min_crown_r
                    x, y, z = p.x, p.y, p.z

            row_v.append(bm.verts.new(Vector((x, y, z))))
        hood_grid.append(row_v)

    for r in range(rows):
        for c in range(cols):
            bm.faces.new((hood_grid[r][c], hood_grid[r][c + 1], hood_grid[r + 1][c + 1], hood_grid[r + 1][c]))

    # 2) Continuous snug neck wrap & scalloped shoulder capelet projected onto shoulders/chest/back
    cap_cols = 32
    cap_rows = 8
    cap_grid: list[list[bmesh.types.BMVert]] = []
    for r in range(cap_rows + 1):
        tv = r / cap_rows  # 0 = upper neck base (tucked cleanly inside hood base), 1 = scalloped shoulder hem
        row_v = []
        for c in range(cap_cols):
            ang = (c / cap_cols) * math.tau  # 0 = front (-Y), pi/2 = left (+X), pi = back (+Y)
            sx = math.sin(ang)
            cy_dir = -math.cos(ang)
            r_lat = (head_r * 0.64) + tv * 0.175
            r_ap = (head_r * 0.60) + tv * 0.130
            # Scalloped front & rear point silhouette; raise rear neck wrap so zero nape skin shows
            scallop = abs(math.cos(ang))
            rear_t = max(0.0, cy_dir)
            z_top = neck_z + 0.088 + 0.032 * rear_t
            z_bot = shld_z - 0.038 * scallop
            z = z_top * (1.0 - tv) + z_bot * tv
            x = head_c.x + sx * r_lat
            y = head_c.y + cy_dir * r_ap
            pt = Vector((x, y, z))

            if shld_bvh is not None:
                probe = Vector((head_c.x + sx * 0.36, head_c.y + cy_dir * 0.34, z))
                loc, nrm, _fidx, _d = shld_bvh.find_nearest(probe if tv > 0.35 else pt)
                if loc is not None and nrm is not None:
                    n_out = nrm.normalized()
                    # Ensure outward push away from neck/chest center
                    radial = Vector((x - head_c.x, y - head_c.y, 0.0))
                    if radial.length > 1e-4 and n_out.dot(radial) < 0.0:
                        n_out = -n_out
                    clear = 0.009 + 0.004 * tv
                    if tv >= 0.25:
                        pt = loc + n_out * clear
                    else:
                        if (pt - loc).dot(n_out) < clear:
                            pt = loc + n_out * clear
            row_v.append(bm.verts.new(pt))
        cap_grid.append(row_v)

    for r in range(cap_rows):
        for c in range(cap_cols):
            cn = (c + 1) % cap_cols
            bm.faces.new((cap_grid[r][c], cap_grid[r][cn], cap_grid[r + 1][cn], cap_grid[r + 1][c]))

    bm.normal_update()
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True

    hood = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(hood)

    bpy.ops.object.select_all(action="DESELECT")
    hood.select_set(True)
    bpy.context.view_layer.objects.active = hood

    sub = hood.modifiers.new("SubsurfHood", "SUBSURF")
    sub.levels = 2
    sub.render_levels = 2
    bpy.ops.object.modifier_apply(modifier=sub.name)

    sm = hood.modifiers.new("SmoothHood", "SMOOTH")
    sm.factor = 0.30
    sm.iterations = 2
    bpy.ops.object.modifier_apply(modifier=sm.name)

    sol = hood.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0045
    sol.offset = 1.0
    bpy.ops.object.modifier_apply(modifier=sol.name)

    hood.data.materials.append(_make_mat("StudioHoodMat", (0.24, 0.27, 0.31, 1.0), 0.60))

    # Weight canopy 100% Head; smooth neck blend into body DATA_TRANSFER on shoulder capelet
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        transfer_body_weights(hood, body_obj, arm_obj, max_influences=4)
        vg_head = hood.vertex_groups.get("Head") or hood.vertex_groups.new(name="Head")
        for vi, v in enumerate(hood.data.vertices):
            wz = v.co.z
            if wz >= neck_z + 0.085:
                for vg in hood.vertex_groups:
                    if vg.name != "Head":
                        try:
                            vg.remove([vi])
                        except RuntimeError:
                            pass
                vg_head.add([vi], 1.0, "REPLACE")
    return hood


def sew_cloth_bandana_mask(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Head_Facemask",
) -> bpy.types.Object:
    """Build a smooth, snug wrapped cloth bandana covering nose bridge, cheeks, mouth & chin.

    Anchored directly below MPFB2 eye sockets and weighted 100% to `Head` so it never pinches
    backward across the lips or stretches when the neck turns.
    """
    head_c, head_r = _head_metrics(body_obj, arm_obj)
    eye_pos = body_obj.get("eye_left_pos")
    eye_z = float(eye_pos[2]) if eye_pos is not None else (head_c.z - 0.015)
    top_nose_z = eye_z - 0.014
    # Cover nose, cheeks, mouth, AND chin completely (snug, tucked cleanly inside hood cheeks)
    front_h = 0.106
    back_h = 0.028

    bm = bmesh.new()
    cols = 28
    rows = 9
    grid: list[list[bmesh.types.BMVert]] = []

    body_inv = body_obj.matrix_world.inverted()
    body_mw = body_obj.matrix_world
    nmat = body_mw.to_3x3()

    for r in range(rows + 1):
        v = r / rows
        row_v = []
        for c in range(cols):
            ang = (c / cols) * math.tau  # 0 = front (-Y), pi/2 = side (+X), pi = back (+Y)
            front_t = math.cos(ang) * 0.5 + 0.5
            top_z = top_nose_z * front_t + (top_nose_z - 0.022) * (1.0 - front_t)
            h = front_h * (front_t ** 0.78) + back_h * (1.0 - front_t)
            z = top_z - v * h

            ray = Vector((math.sin(ang), -math.cos(ang), 0.0)).normalized()
            probe = Vector((head_c.x, head_c.y, z)) + ray * 0.22
            hit, loc, nrm, _ = body_obj.closest_point_on_mesh(body_inv @ probe)
            if hit:
                wp = body_mw @ loc
                wn = (nmat @ nrm).normalized()
                # Slightly more clearance over front nose/lips so cloth drapes smoothly with zero imprint
                clear = 0.0022 + 0.0025 * front_t
                pt = wp + wn * clear
            else:
                pt = Vector((head_c.x + ray.x * (head_r + 0.008), head_c.y + ray.y * (head_r + 0.008), z))
            row_v.append(bm.verts.new(pt))
        grid.append(row_v)

    for r in range(rows):
        for c in range(cols):
            cn = (c + 1) % cols
            bm.faces.new((grid[r][c], grid[r][cn], grid[r + 1][cn], grid[r + 1][c]))

    bm.normal_update()
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True

    mask = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(mask)

    # Light smoothing so cloth hugs face & jaw cleanly without bridging cheek-to-ear
    sm = mask.modifiers.new("SmoothMask", "SMOOTH")
    sm.factor = 0.38
    sm.iterations = 3
    bpy.ops.object.select_all(action="DESELECT")
    mask.select_set(True)
    bpy.context.view_layer.objects.active = mask
    bpy.ops.object.modifier_apply(modifier=sm.name)

    sub = mask.modifiers.new("SubsurfMask", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 1
    bpy.ops.object.modifier_apply(modifier=sub.name)

    # Subtle horizontal cloth wrap folds
    bm_p = bmesh.new()
    bm_p.from_mesh(mask.data)
    bm_p.normal_update()
    for vert in bm_p.verts:
        pleat = math.sin(vert.co.z * 165.0) * 0.0011
        vert.co += vert.normal * (0.0014 + pleat)
    bm_p.to_mesh(mask.data)
    bm_p.free()

    sol = mask.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0022
    sol.offset = 1.0
    bpy.ops.object.modifier_apply(modifier=sol.name)

    mask.data.materials.append(_make_mat("StudioMaskMat", (0.18, 0.19, 0.22, 1.0), 0.58))
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        vg_h = mask.vertex_groups.new(name="Head")
        vg_h.add([v.index for v in mask.data.vertices], 1.0, "REPLACE")
        mask.parent = arm_obj
        amod = mask.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj
        amod.use_deform_preserve_volume = False
    return mask


def _forearm_cut_planes(arm_obj: bpy.types.Object | None, frac: float = 0.42) -> list[tuple[Vector, Vector, bool]]:
    """Return `(plane_co, plane_no, is_left)` perpendicular to LowerArm.L/.R."""
    cuts = []
    if arm_obj is None:
        return cuts
    for bn, is_left in (("LowerArm.L", True), ("LowerArm.R", False)):
        b = arm_obj.data.bones.get(bn)
        if b is None:
            continue
        p0 = arm_obj.matrix_world @ b.head_local
        p1 = arm_obj.matrix_world @ b.tail_local
        axis = (p1 - p0)
        if axis.length < 1e-4:
            continue
        cuts.append((p0 + axis * frac, axis.normalized(), is_left))
    return cuts


def build_tunic_with_clean_cuffs(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Tunic_Jerkin",
) -> bpy.types.Object:
    """Conformal torso + clean perpendicular-cut sleeves + flared medieval tunic skirt."""
    cuts = _forearm_cut_planes(arm_obj, frac=0.45)

    def pred(p: Vector) -> bool:
        if not (0.785 <= p.z <= 1.298):
            return False
        for cp, cn, _ in cuts:
            if (p - cp).dot(cn) > 0.004 and abs(p.x) > 0.22:
                return False
        return abs(p.x) <= 0.46

    def sculpt(p: Vector, n: Vector) -> Vector:
        seam = 0.0025 * math.exp(-((abs(p.x) - 0.085) / 0.014) ** 2)
        return p + n * seam

    bisects = [
        (Vector((0.0, 0.0, 0.790)), Vector((0.0, 0.0, 1.0)), False, True),
        (Vector((0.0, 0.0, 1.295)), Vector((0.0, 0.0, 1.0)), True, False),
    ]
    for cp, cn, _ in cuts:
        # Keep proximal sleeve side (Wait: only bisect verts near that arm by doing it via predicate/clean cuff)
        pass

    tunic_obj = extract_conformal_shell(
        body_obj,
        name,
        pred,
        offset_m=0.008,
        thickness_m=0.0,
        sculpt_fn=sculpt,
        smooth_iters=3,
        material=_make_mat("StudioTunicMat", (0.28, 0.26, 0.24, 1.0), 0.54),
        arm_obj=None,
        bisect_planes=bisects,
    )

    # Trim sleeve cuffs cleanly perpendicular to each forearm axis
    if cuts:
        bm_c = bmesh.new()
        bm_c.from_mesh(tunic_obj.data)
        for cp, cn, is_left in cuts:
            arm_geom = [
                f for f in bm_c.faces
                if (f.calc_center_median().x > 0.18 if is_left else f.calc_center_median().x < -0.18)
            ]
            if arm_geom:
                verts_set = list({v for f in arm_geom for v in f.verts})
                edges_set = list({e for f in arm_geom for e in f.edges})
                bmesh.ops.bisect_plane(
                    bm_c,
                    geom=verts_set + edges_set + arm_geom,
                    dist=1e-4,
                    plane_co=cp,
                    plane_no=cn,
                    clear_outer=True,
                    clear_inner=False,
                )
        bm_c.normal_update()
        bm_c.to_mesh(tunic_obj.data)
        bm_c.free()

    # Append clean flared elliptical medieval tunic skirt centered on the measured upper tunic waist
    bm = bmesh.new()
    bm.from_mesh(tunic_obj.data)
    waist_vs = [v.co for v in bm.verts if 0.79 <= v.co.z <= 0.85 and abs(v.co.x) <= 0.22]
    waist_cx = (sum(p.x for p in waist_vs) / len(waist_vs)) if waist_vs else 0.0
    waist_cy = (sum(p.y for p in waist_vs) / len(waist_vs)) if waist_vs else 0.0
    waist_rx = max((abs(p.x - waist_cx) for p in waist_vs), default=0.145)
    waist_ry = max((abs(p.y - waist_cy) for p in waist_vs), default=0.110)

    sk_cols = 32
    sk_rows = 7
    sk_grid: list[list[bmesh.types.BMVert]] = []
    for r in range(sk_rows + 1):
        tv = r / sk_rows
        rx = waist_rx * (1.03 + tv * 0.42)
        ry = waist_ry * (1.03 + tv * 0.44)
        base_z = 0.820 - tv * (0.820 - 0.630)
        row_v = []
        for c in range(sk_cols):
            a = (c / sk_cols) * math.tau
            x = waist_cx + math.sin(a) * rx
            y = waist_cy - math.cos(a) * ry
            pleat = math.sin(a * 10.0) * 0.0048 * tv
            z = base_z
            if y < waist_cy and abs(x - waist_cx) < 0.036 and tv > 0.35:
                slit_t = (1.0 - abs(x - waist_cx) / 0.036) * ((tv - 0.35) / 0.65)
                z += 0.065 * slit_t
            row_v.append(bm.verts.new(Vector((x + math.sin(a) * pleat, y - math.cos(a) * pleat, z))))
        sk_grid.append(row_v)
    for r in range(sk_rows):
        for c in range(sk_cols):
            cn_i = (c + 1) % sk_cols
            bm.faces.new((sk_grid[r][c], sk_grid[r][cn_i], sk_grid[r + 1][cn_i], sk_grid[r + 1][c]))
    bm.normal_update()
    bm.to_mesh(tunic_obj.data)
    bm.free()
    for p in tunic_obj.data.polygons:
        p.use_smooth = True

    sol = tunic_obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0038
    sol.offset = 1.0
    bpy.ops.object.select_all(action="DESELECT")
    tunic_obj.select_set(True)
    bpy.context.view_layer.objects.active = tunic_obj
    bpy.ops.object.modifier_apply(modifier=sol.name)

    transfer_body_weights(tunic_obj, body_obj, arm_obj, max_influences=4)
    return tunic_obj


def build_fitted_leather_gloves_and_bracers(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Bracers_Gloves",
) -> bpy.types.Object:
    """Skin-tight fitted leather gloves (+1.6 mm, NO Solidify on fingers!) + forearm bracer cuff."""
    cuts = _forearm_cut_planes(arm_obj, frac=0.38)
    wrist_cuts = _forearm_cut_planes(arm_obj, frac=0.92)

    bm = bmesh.new()
    bm.from_mesh(body_obj.data)
    mw = body_obj.matrix_world
    nmat = mw.to_3x3()

    keep_faces = []
    for f in bm.faces:
        fc = mw @ f.calc_center_median()
        if fc.z > 0.72 and any((fc - cp).dot(cn) >= -0.003 and (fc.x > 0.18 if is_l else fc.x < -0.18) for cp, cn, is_l in cuts):
            keep_faces.append(f)
    keep_set = set(keep_faces)
    to_del = [f for f in bm.faces if f not in keep_set]
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")

    # Clean perpendicular cuff bisect on both forearms
    for cp, cn, is_l in cuts:
        side_faces = [f for f in bm.faces if (mw @ f.calc_center_median()).x * (1.0 if is_l else -1.0) > 0.18]
        if side_faces:
            vs = list({v for f in side_faces for v in f.verts})
            es = list({e for f in side_faces for e in f.edges})
            bmesh.ops.bisect_plane(
                bm,
                geom=vs + es + side_faces,
                dist=1e-4,
                plane_co=mw.inverted() @ cp,
                plane_no=(mw.inverted().to_3x3() @ cn).normalized(),
                clear_outer=False,
                clear_inner=True,
            )

    bm.normal_update()
    # Skin-tight +1.6 mm on fingers/hands, raised +5.2 mm cuff & subtle strap bands on forearm bracer only!
    for v in bm.verts:
        wp = mw @ v.co
        wn = (nmat @ v.normal).normalized()
        off = 0.0016
        for (cp, cn, is_l), (wp_cut, _, _) in zip(cuts, wrist_cuts):
            if wp.x * (1.0 if is_l else -1.0) > 0.18:
                d_cuff = (wp - cp).dot(cn)
                d_wrist = (wp - wp_cut).dot(cn)
                if d_cuff >= -0.005 and d_wrist <= 0.0:
                    off = 0.0052
                    if d_cuff < 0.018 or abs(d_wrist + 0.016) < 0.009:
                        off += 0.0022
        v.co = wp + wn * off

    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.data.materials.append(_make_mat("StudioBracersMat", (0.26, 0.22, 0.19, 1.0), 0.50))
    transfer_body_weights(obj, body_obj, arm_obj, max_influences=4)
    return obj


def build_overlay_spaulders(
    hood_obj: bpy.types.Object,
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Spaulders_Armor",
) -> bpy.types.Object:
    """Compact layered leather shoulder guards centered on UpperArm.L/.R, clear of the smooth hood mantle."""
    sh_l_z = arm_obj.data.bones["UpperArm.L"].head_local.z if (arm_obj and "UpperArm.L" in arm_obj.data.bones) else 1.21
    sh_l_x = abs(arm_obj.data.bones["UpperArm.L"].head_local.x) if (arm_obj and "UpperArm.L" in arm_obj.data.bones) else 0.165

    bm = bmesh.new()
    bm.from_mesh(hood_obj.data)
    mw = hood_obj.matrix_world
    nmat = mw.to_3x3()

    to_del = []
    for f in bm.faces:
        fc = mw @ f.calc_center_median()
        if not ((sh_l_z - 0.045) <= fc.z <= (sh_l_z + 0.060) and (sh_l_x - 0.050) <= abs(fc.x) <= (sh_l_x + 0.075)):
            to_del.append(f)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    bm.normal_update()

    # Push cleanly outside hood mantle so zero overlap faces occur
    for v in bm.verts:
        wp = mw @ v.co
        wn = (nmat @ v.normal).normalized()
        ridge = 0.0038 if (sh_l_z - 0.005 <= wp.z <= sh_l_z + 0.018) else 0.0
        v.co = wp + wn * (0.0075 + ridge)

    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj

    sm = obj.modifiers.new("SmoothSpaulders", "SMOOTH")
    sm.factor = 0.50
    sm.iterations = 4
    bpy.ops.object.modifier_apply(modifier=sm.name)

    sol = obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0042
    sol.offset = 1.0
    bpy.ops.object.modifier_apply(modifier=sol.name)

    obj.data.materials.append(_make_mat("StudioSpaulderMat", (0.28, 0.25, 0.23, 1.0), 0.44))
    transfer_body_weights(obj, body_obj, arm_obj, max_influences=4)
    return obj


def build_tall_boots_over_mpfb_shoes(
    body_obj: bpy.types.Object,
    mpfb_shoes_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object | None = None,
) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Tall laced leather boots combining MPFB2's artist-modeled shoes03.mhclo + clean calf shaft."""
    def shaft_pred(p: Vector) -> bool:
        return 0.055 <= p.z <= 0.345 and abs(p.x) <= 0.21

    def shaft_sculpt(p: Vector, n: Vector) -> Vector:
        cuff = 0.011 * ((p.z - 0.29) / 0.055) if p.z > 0.29 else 0.0
        return p + n * cuff

    boots_obj = extract_conformal_shell(
        body_obj,
        "Boots_Leather",
        shaft_pred,
        offset_m=0.0085,
        thickness_m=0.0045,
        sculpt_fn=shaft_sculpt,
        smooth_iters=4,
        material=_make_mat("StudioBootsMat", (0.24, 0.20, 0.18, 1.0), 0.48),
        arm_obj=None,
        bisect_planes=[
            (Vector((0.0, 0.0, 0.058)), Vector((0.0, 0.0, 1.0)), False, True),
            (Vector((0.0, 0.0, 0.342)), Vector((0.0, 0.0, 1.0)), True, False),
        ],
    )

    if mpfb_shoes_obj is not None:
        mpfb_shoes_obj.data.materials.clear()
        mpfb_shoes_obj.data.materials.append(boots_obj.data.materials[0])
        bpy.ops.object.select_all(action="DESELECT")
        boots_obj.select_set(True)
        mpfb_shoes_obj.select_set(True)
        bpy.context.view_layer.objects.active = boots_obj
        bpy.ops.object.join()
    else:
        bm_b = bmesh.new()
        bm_b.from_mesh(boots_obj.data)
        for sx in (-1.0, 1.0):
            pts = [v.co for v in body_obj.data.vertices if 0.03 <= v.co.z <= 0.095 and (v.co.x * sx) > 0.02]
            cx = sum(p.x for p in pts) / len(pts) if pts else sx * 0.090
            cy = sum(p.y for p in pts) / len(pts) if pts else 0.005
            toe_xf = Matrix.Translation((cx, cy - 0.058, 0.042)) @ Matrix.Diagonal((0.052, 0.112, 0.044, 1.0))
            bmesh.ops.create_uvsphere(bm_b, u_segments=18, v_segments=12, radius=1.0, matrix=toe_xf)
            _add_beveled_box(bm_b, Vector((cx, cy - 0.054, 0.015)), (0.094, 0.218, 0.028), bevel=0.007)
            _add_beveled_box(bm_b, Vector((cx, cy + 0.022, 0.036)), (0.092, 0.078, 0.068), bevel=0.008)
        bm_b.to_mesh(boots_obj.data)
        bm_b.free()

    # Clamp sole bottom strictly >= 0.0
    for v in boots_obj.data.vertices:
        if v.co.z < 0.0:
            v.co.z = 0.0
    boots_obj.data.update()
    for p in boots_obj.data.polygons:
        p.use_smooth = True

    # Build flush shin laces & ankle buckle directly on boots_obj surface
    bm_l = bmesh.new()
    for sx in (-1.0, 1.0):
        pts = [v.co for v in body_obj.data.vertices if 0.03 <= v.co.z <= 0.095 and (v.co.x * sx) > 0.02]
        cx = sum(p.x for p in pts) / len(pts) if pts else sx * 0.090
        cy = sum(p.y for p in pts) / len(pts) if pts else 0.005
        z_levels = [0.145, 0.176, 0.207, 0.238, 0.269, 0.300]
        lace_hw = 0.013

        def _shin(lx: float, lz: float) -> Vector:
            hit, loc, nrm, _ = boots_obj.closest_point_on_mesh(Vector((lx, cy - 0.075, lz)))
            if hit and abs(loc.z - lz) < 0.03:
                return loc + nrm.normalized() * 0.0014
            return Vector((lx, cy - 0.044, lz))

        for i in range(len(z_levels) - 1):
            p_l0 = _shin(cx - lace_hw, z_levels[i])
            p_r0 = _shin(cx + lace_hw, z_levels[i])
            p_l1 = _shin(cx - lace_hw, z_levels[i + 1])
            p_r1 = _shin(cx + lace_hw, z_levels[i + 1])
            _add_tube(bm_l, p_l0, p_r1, 0.0034, segs=6)
            _add_tube(bm_l, p_r0, p_l1, 0.0034, segs=6)
            for ep in (p_l0, p_r0):
                bmesh.ops.create_uvsphere(bm_l, u_segments=8, v_segments=6, radius=0.0044, matrix=Matrix.Translation(ep))

        b_hit, b_loc, b_nrm, _ = boots_obj.closest_point_on_mesh(Vector((cx + sx * 0.09, cy - 0.008, 0.115)))
        b_pos = (b_loc + b_nrm.normalized() * 0.003) if b_hit else Vector((cx + sx * 0.046, cy - 0.008, 0.115))
        _add_beveled_box(bm_l, b_pos, (0.010, 0.022, 0.020), bevel=0.003)

    laces_mesh = bpy.data.meshes.new("BootLaces_TrimMesh")
    bm_l.to_mesh(laces_mesh)
    bm_l.free()
    for p in laces_mesh.polygons:
        p.use_smooth = True
    laces_obj = bpy.data.objects.new("BootLaces_Trim", laces_mesh)
    bpy.context.scene.collection.objects.link(laces_obj)
    laces_obj.data.materials.append(_make_mat("StudioLacesMat", (0.56, 0.50, 0.40, 1.0), 0.42))

    transfer_body_weights(boots_obj, body_obj, arm_obj, max_influences=4)
    transfer_body_weights(laces_obj, body_obj, arm_obj, max_influences=4)
    return boots_obj, laces_obj
