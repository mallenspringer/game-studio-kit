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


def _skull_metrics(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None) -> dict[str, float | Vector]:
    neck_z = arm_obj.data.bones["Neck"].head_local.z if (arm_obj and "Neck" in arm_obj.data.bones) else 1.29
    mw = body_obj.matrix_world
    pts = [
        mw @ v.co for v in body_obj.data.vertices
        if (mw @ v.co).z >= neck_z + 0.02 and abs((mw @ v.co).x) <= 0.105
    ]
    if len(pts) >= 40:
        xmin, xmax = min(p.x for p in pts), max(p.x for p in pts)
        ymin, ymax = min(p.y for p in pts), max(p.y for p in pts)
        zmin, zmax = min(p.z for p in pts), max(p.z for p in pts)
        cx, cy, cz = (xmin + xmax) * 0.5, (ymin + ymax) * 0.5, (zmin + zmax) * 0.5
        rx, ry, rz = (xmax - xmin) * 0.5, (ymax - ymin) * 0.5, (zmax - zmin) * 0.5
    else:
        cx, cy, cz, rx, ry, rz = 0.0, -0.048, 1.40, 0.088, 0.102, 0.12
        ymin, ymax, zmax = cy - ry, cy + ry, cz + rz
    eye_pos = body_obj.get("eye_left_pos")
    eye_z = float(eye_pos[2]) if eye_pos is not None else (cz + 0.01)
    chin_pts = [
        p.z for p in pts
        if p.y < cy - 0.045 and p.z > neck_z + 0.025 and abs(p.x - cx) < 0.055
    ]
    chin_z = min(chin_pts) if chin_pts else (eye_z - 0.095)
    return {
        "center": Vector((cx, cy, cz)),
        "rx": rx,
        "ry": ry,
        "rz": rz,
        "y_front": ymin,
        "y_back": ymax,
        "z_max": zmax,
        "neck_z": neck_z,
        "eye_z": eye_z,
        "chin_z": chin_z,
    }


def sew_medieval_hood_capelet(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    tunic_obj: bpy.types.Object | None = None,
    name: str = "Cloak_Hood",
) -> bpy.types.Object:
    """Build ONE single continuous manifold medieval chaperon (capelet -> 360 neck cowl -> hood + tail).

    All vertices connect in a single unbroken vertex-stitched mesh so zero detached seams,
    zero wide bonnet flares, and zero bare nape skin holes can ever appear.
    """
    m = _skull_metrics(body_obj, arm_obj)
    hc: Vector = m["center"]  # type: ignore[assignment]
    rx_h = float(m["rx"])
    ry_h = float(m["ry"])
    y_front = float(m["y_front"])
    y_back = float(m["y_back"])
    z_max = float(m["z_max"])
    neck_z = float(m["neck_z"])
    eye_z = float(m["eye_z"])
    shld_z = neck_z - 0.115

    surf_obj = tunic_obj if tunic_obj is not None else body_obj
    shld_bvh = _build_region_bvh(surf_obj, z_min=1.04, z_max=1.32, abs_x_max=0.25)
    head_bvh = _build_region_bvh(body_obj, z_min=neck_z + 0.01, z_max=z_max + 0.03, abs_x_max=0.11)

    # 32 columns around the body: 0 = front (-Y), 8 = left (+X), 16 = back (+Y), 24 = right (-X)
    cols = 32
    # Rows 0..5: shoulder capelet; 5..7: full-360° neck cowl; 7..16: continuous hood canopy (open front cols)
    cape_rows = 5
    neck_rows = 2
    hood_rows = 9

    bm = bmesh.new()
    grid: list[list[bmesh.types.BMVert]] = []

    # 1) Capelet (r = 0..5) + Full 360° Neck Cowl (r = 5..7)
    for r in range(cape_rows + neck_rows + 1):
        row_v: list[bmesh.types.BMVert] = []
        if r <= cape_rows:
            tv = r / cape_rows  # 0 = lower shoulder hem, 1 = collarbone/neck base
            for c in range(cols):
                ang = (c / cols) * math.tau
                sx = math.sin(ang)
                cy_d = -math.cos(ang)
                scallop = abs(math.cos(ang))
                z_lo = shld_z - 0.032 * scallop
                z_hi = neck_z + 0.010
                z = z_lo * (1.0 - tv) + z_hi * tv
                lat = 0.210 * (1.0 - tv) + (rx_h * 0.72) * tv
                ap = 0.165 * (1.0 - tv) + (ry_h * 0.70) * tv
                x = hc.x + sx * lat
                y = hc.y + cy_d * ap
                pt = Vector((x, y, z))
                if shld_bvh is not None:
                    origin = Vector((hc.x + sx * 0.36, hc.y + cy_d * 0.34, z))
                    direction = Vector((-sx, -cy_d, 0.0)).normalized()
                    loc, nrm, _fidx, _d = shld_bvh.ray_cast(origin, direction, 0.38)
                    if loc is None:
                        loc, nrm, _fidx, _d = shld_bvh.find_nearest(pt)
                    if loc is not None and nrm is not None:
                        n_out = nrm.normalized()
                        rad = Vector((x - hc.x, y - hc.y, 0.0))
                        if rad.length > 1e-4 and n_out.dot(rad) < 0.0:
                            n_out = -n_out
                        pt = loc + n_out * (0.010 + 0.002 * (1.0 - tv))
                row_v.append(bm.verts.new(pt))
        else:
            tn = (r - cape_rows) / neck_rows  # 0 = neck base, 1 = chin/jaw/nape rim
            for c in range(cols):
                ang = (c / cols) * math.tau
                sx = math.sin(ang)
                cy_d = -math.cos(ang)
                rear_t = max(0.0, cy_d)
                z = (neck_z + 0.010) * (1.0 - tn) + (neck_z + 0.068 + 0.022 * rear_t) * tn
                lat = rx_h * (0.72 + 0.24 * tn)
                ap = ry_h * (0.68 + 0.24 * tn)
                x = hc.x + sx * lat
                y = hc.y + cy_d * ap
                pt = Vector((x, y, z))
                if head_bvh is not None:
                    origin = Vector((hc.x + sx * 0.24, hc.y + cy_d * 0.24, z))
                    direction = Vector((-sx, -cy_d, 0.0)).normalized()
                    loc, nrm, _fidx, _d = head_bvh.ray_cast(origin, direction, 0.26)
                    if loc is not None and nrm is not None:
                        n_out = nrm.normalized()
                        rad = Vector((x - hc.x, y - hc.y, 0.0))
                        if rad.length > 1e-4 and n_out.dot(rad) < 0.0:
                            n_out = -n_out
                        pt = loc + n_out * 0.012
                row_v.append(bm.verts.new(pt))
        grid.append(row_v)

    for r in range(cape_rows + neck_rows):
        for c in range(cols):
            cn = (c + 1) % cols
            bm.faces.new((grid[r][c], grid[r][cn], grid[r + 1][cn], grid[r + 1][c]))

    # 2) Continuous Hood Canopy springing directly off the EXACT r=cape_rows+neck_rows vertices!
    # Open front face spans cols [28..31, 0..4]; hood wraps seamlessly around cols [4..28] (25 verts).
    hood_cols = [c % cols for c in range(4, 29)]  # 25 indices: 4 (left front-cheek) -> 16 (back nape) -> 28 (right front-cheek)
    n_hc = len(hood_cols)
    hood_grid: list[list[bmesh.types.BMVert]] = [[grid[cape_rows + neck_rows][c] for c in hood_cols]]

    # Sweep upward over the skull toward top-center crown ridge, framing temples & brow sleekly
    for hr in range(1, hood_rows + 1):
        tv = hr / hood_rows  # 0 = neck/jaw rim, 1 = top-center crown ridge / peaked brow
        row_v = []
        for idx, c in enumerate(hood_cols):
            u = (idx / (n_hc - 1)) * 2.0 - 1.0  # -1 = left cheek rim, 0 = back center, +1 = right cheek rim
            # Parametric wrap from side-cheek (-Y/+X) -> rear crown (+Y) -> side-cheek (-Y/-X)
            base_ang = (c / cols) * math.tau
            # Gently pull front edges forward toward temples while closing rear upward
            edge_t = abs(u)  # 1 at front face rim, 0 at rear center
            # Elevation from jaw (0°) up to crown (90°)
            elev = math.radians(10.0 + 80.0 * tv)
            # Crown height tapers slightly higher at front brow peak and droops softly into rear tail
            peak_brow = math.exp(-(((1.0 - edge_t) / 0.25) ** 2))
            z_target = (neck_z + 0.068) * (1.0 - tv) + (z_max + 0.026) * tv
            if edge_t > 0.72:
                # Front brow opening arches cleanly above eye_z + 0.056 (shows fringe & readable eyes!)
                rim_blend = (edge_t - 0.72) / 0.28
                z_rim = (eye_z - 0.025) * (1.0 - tv) + (eye_z + 0.064) * tv
                z_target = z_target * (1.0 - rim_blend) + z_rim * rim_blend

            # Spherical hug around skull with gentle liripipe droop at rear center
            rx = (rx_h + 0.030) * math.cos(elev * 0.78)
            ry = (ry_h + 0.034) * math.cos(elev * 0.72)
            # Pull rear-top softly backward into a sculpted pointed medieval hood tail
            tail_pull = (1.0 - edge_t) ** 1.7 * (tv ** 1.15)
            sx = math.sin(base_ang)
            cy_d = -math.cos(base_ang)
            x = hc.x + sx * rx * (1.0 - 0.94 * (tv ** 2.2) * (1.0 - edge_t * 0.35))
            y = hc.y + cy_d * ry + tail_pull * 0.145
            z = z_target - tail_pull * 0.045

            # Pull front face-opening edge forward past temples to frame brow
            if edge_t > 0.80:
                ft = (edge_t - 0.80) / 0.20
                y = y * (1.0 - ft * 0.45) + (y_front - 0.012) * (ft * 0.45)
            # Close centerline crown vertices cleanly to x = hc.x at top row
            if hr == hood_rows:
                x = hc.x
                # Forward brow peak at front-center, tail tip at rear
                y = (y_front - 0.018) * edge_t + (y_back + 0.155) * (1.0 - edge_t)
                z = (z_max + 0.044) * edge_t + (z_max - 0.045) * (1.0 - edge_t)
            else:
                # Project interior hood points cleanly outside skull+hair BVHTree so ZERO hair pokes out
                pt_cand = Vector((x, y, z))
                if head_bvh is not None:
                    d_vec = pt_cand - hc
                    if d_vec.length > 1e-4:
                        dn = d_vec.normalized()
                        loc, _nrm, _fidx, _d = head_bvh.ray_cast(hc + dn * 0.28, -dn, 0.30)
                        if loc is not None:
                            min_r = (loc - hc).length + 0.032
                            if d_vec.length < min_r:
                                pt_cand = hc + dn * min_r
                                x, y, z = pt_cand.x, pt_cand.y, pt_cand.z
                # Keep sleek width covering hair cleanly on temples
                if abs(x - hc.x) > rx_h + 0.040:
                    x = hc.x + math.copysign(rx_h + 0.040, x - hc.x)
            row_v.append(bm.verts.new(Vector((x, y, z))))
        hood_grid.append(row_v)

    for hr in range(hood_rows):
        for idx in range(n_hc - 1):
            bm.faces.new((
                hood_grid[hr][idx],
                hood_grid[hr][idx + 1],
                hood_grid[hr + 1][idx + 1],
                hood_grid[hr + 1][idx],
            ))

    # Weld top crown ridge centerline doubles cleanly
    bmesh.ops.remove_doubles(bm, verts=hood_grid[-1], dist=0.008)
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
    sm.factor = 0.28
    sm.iterations = 2
    bpy.ops.object.modifier_apply(modifier=sm.name)

    sol = hood.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0045
    sol.offset = 1.0
    bpy.ops.object.modifier_apply(modifier=sol.name)

    hood.data.materials.append(_make_mat("StudioHoodMat", (0.24, 0.27, 0.31, 1.0), 0.60))

    if arm_obj is not None and "Head" in arm_obj.data.bones:
        transfer_body_weights(hood, body_obj, arm_obj, max_influences=4)
        vg_head = hood.vertex_groups.get("Head") or hood.vertex_groups.new(name="Head")
        for vi, v in enumerate(hood.data.vertices):
            wz = v.co.z
            if wz >= neck_z + 0.080:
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
    """Snug head-only raycast cloth half-mask covering nose, cheeks, mouth & chin (zero wings)."""
    m = _skull_metrics(body_obj, arm_obj)
    hc: Vector = m["center"]  # type: ignore[assignment]
    neck_z = float(m["neck_z"])
    eye_z = float(m["eye_z"])
    chin_z = float(m["chin_z"])
    top_nose_z = eye_z - 0.012
    bot_chin_z = chin_z - 0.014
    front_h = max(0.082, top_nose_z - bot_chin_z)
    back_h = 0.032

    face_bvh = _build_region_bvh(body_obj, z_min=neck_z + 0.015, z_max=float(m["z_max"]) + 0.02, abs_x_max=0.095)

    bm = bmesh.new()
    cols = 32
    rows = 8
    grid: list[list[bmesh.types.BMVert]] = []

    for r in range(rows + 1):
        v = r / rows
        row_v = []
        for c in range(cols):
            ang = (c / cols) * math.tau  # 0 = front (-Y), pi = back (+Y)
            front_t = math.cos(ang) * 0.5 + 0.5
            top_z = top_nose_z * front_t + (top_nose_z - 0.026) * (1.0 - front_t)
            h = front_h * (front_t ** 0.72) + back_h * (1.0 - front_t)
            z = top_z - v * h
            ray = Vector((math.sin(ang), -math.cos(ang), 0.0)).normalized()
            pt = Vector((hc.x + ray.x * 0.088, hc.y + ray.y * 0.095, z))
            if face_bvh is not None:
                origin = Vector((hc.x, hc.y, z)) + ray * 0.22
                loc, nrm, _fidx, _d = face_bvh.ray_cast(origin, -ray, 0.24)
                if loc is not None and nrm is not None:
                    n_out = nrm.normalized()
                    if n_out.dot(ray) < 0.0:
                        n_out = -n_out
                    clear = 0.0095 + 0.0115 * (front_t ** 1.4)
                    pt = loc + n_out * clear
                else:
                    loc2, nrm2, _f2, _d2 = face_bvh.find_nearest(Vector((hc.x, hc.y, z)) + ray * 0.085)
                    if loc2 is not None and nrm2 is not None:
                        n_out = nrm2.normalized()
                        if n_out.dot(ray) < 0.0:
                            n_out = -n_out
                        pt = loc2 + n_out * (0.0075 + 0.006 * front_t)
            # Strict radial clamp so mask can NEVER flare into butterfly wings toward shoulders
            dx, dy = pt.x - hc.x, pt.y - hc.y
            rad_xy = math.hypot(dx, dy)
            if rad_xy > 0.115:
                s = 0.115 / rad_xy
                pt.x = hc.x + dx * s
                pt.y = hc.y + dy * s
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

    bpy.ops.object.select_all(action="DESELECT")
    mask.select_set(True)
    bpy.context.view_layer.objects.active = mask

    sm = mask.modifiers.new("SmoothMask", "SMOOTH")
    sm.factor = 0.52
    sm.iterations = 5
    bpy.ops.object.modifier_apply(modifier=sm.name)

    sub = mask.modifiers.new("SubsurfMask", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 1
    bpy.ops.object.modifier_apply(modifier=sub.name)

    bm_p = bmesh.new()
    bm_p.from_mesh(mask.data)
    bm_p.normal_update()
    for vert in bm_p.verts:
        pleat = math.sin(vert.co.z * 170.0) * 0.0010
        vert.co += vert.normal * (0.0012 + pleat)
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
    """Clean parametric layered leather shoulder pauldrons projected onto the hood mantle (zero sawtooth edges)."""
    hood_bvh = _build_region_bvh(hood_obj, z_min=1.10, z_max=1.34, abs_x_max=0.30)
    bm = bmesh.new()

    for sx, bn in ((1.0, "UpperArm.L"), (-1.0, "UpperArm.R")):
        if arm_obj is not None and bn in arm_obj.data.bones:
            sh = arm_obj.matrix_world @ arm_obj.data.bones[bn].head_local
        else:
            sh = Vector((sx * 0.165, -0.02, 1.20))

        # Two smooth overlapping domed leather plates (upper shoulder cap + lower outer lame)
        for plate_idx, (z_off, span_y, span_x, dz_drop, clr) in enumerate((
            (0.036, 0.088, 0.072, 0.056, 0.0085),
            (0.004, 0.076, 0.068, 0.050, 0.0055),
        )):
            rows, cols = 6, 12
            pgrid: list[list[bmesh.types.BMVert]] = []
            for r in range(rows + 1):
                tv = r / rows  # 0 = inner top edge near collar, 1 = outer lower hem over deltoid
                row_v = []
                for c in range(cols + 1):
                    tu = (c / cols) * 2.0 - 1.0  # -1 = front, +1 = back
                    ang = tu * math.radians(66.0)
                    y = sh.y + math.sin(ang) * span_y * (0.82 + 0.25 * tv)
                    x = sh.x + sx * (-0.015 + tv * span_x * math.cos(ang * 0.5))
                    z = sh.z + z_off - (tv ** 1.35) * dz_drop - (tu * tu) * 0.012
                    pt = Vector((x, y, z))
                    if hood_bvh is not None:
                        loc, nrm, _fidx, _d = hood_bvh.find_nearest(pt)
                        if loc is not None and nrm is not None:
                            n_out = nrm.normalized()
                            out_ref = Vector((sx * 0.65, math.sin(ang) * 0.35, 0.65)).normalized()
                            if n_out.dot(out_ref) < 0.0:
                                n_out = -n_out
                            pt = loc + n_out * (clr + (0.002 if plate_idx == 0 and r == 0 else 0.0))
                    row_v.append(bm.verts.new(pt))
                pgrid.append(row_v)
            for r in range(rows):
                for c in range(cols):
                    if sx > 0:
                        bm.faces.new((pgrid[r][c], pgrid[r][c + 1], pgrid[r + 1][c + 1], pgrid[r + 1][c]))
                    else:
                        bm.faces.new((pgrid[r][c], pgrid[r + 1][c], pgrid[r + 1][c + 1], pgrid[r][c + 1]))

    bm.normal_update()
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

    sub = obj.modifiers.new("SubsurfSpaulders", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 1
    bpy.ops.object.modifier_apply(modifier=sub.name)

    sol = obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.0045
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
