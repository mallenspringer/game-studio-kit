"""Reusable plate-armor, helm, broadsword, scabbard & shield builders (Character Pipeline v3).

Designed for armored tabletop miniature heroes (Warrior, Knight, Paladin, Dragoon, Dark Knight,
Cleric) using BVHTree ray-cast outward projection, crisp SUBSURF + SOLIDIFY bevel silhouettes,
and Paintshop-compatible semantic mesh names:
  - Armor_Cuirass / Armor_Greaves / Armor_Vambraces / Spaulders_Armor / LeftShield_Round -> armor_pads
  - ArmorStraps_Leather / GreaveStraps_Leather -> leather_boots
  - GreaveBuckles_Trim / LeftShieldRim_Trim / BeltTrim_Buckles -> laces_trim
  - Headgear_Helm / Headgear_Horns -> headgear
"""

from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from studio_cloth_tailor import _build_region_bvh, _skull_metrics
from studio_garments import _add_beveled_box, _add_flat_strap_strip, transfer_body_weights


def _make_armor_mat(
    name: str,
    rgba: tuple[float, float, float, float],
    roughness: float = 0.28,
    metallic: float = 0.85,
) -> bpy.types.Material:
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = rgba
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = metallic
    return mat


def _restrict_weights_to_bones(
    obj: bpy.types.Object,
    allowed: tuple[str, ...],
    fallback_bone: str,
) -> None:
    allowed_set = set(allowed)
    for vg in list(obj.vertex_groups):
        if vg.name not in allowed_set:
            obj.vertex_groups.remove(vg)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.vertex_group_normalize_all(lock_active=False)
    unweighted = [v.index for v in obj.data.vertices if not any(g.weight > 1e-4 for g in v.groups)]
    if unweighted:
        fb = obj.vertex_groups.get(fallback_bone) or obj.vertex_groups.new(name=fallback_bone)
        fb.add(unweighted, 1.0, "REPLACE")


def _apply_subsurf_solidify(obj: bpy.types.Object, sub_levels: int = 1, thickness: float = 0.0055, offset: float = 1.0) -> None:
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    if sub_levels > 0:
        sub = obj.modifiers.new("SubsurfArmor", "SUBSURF")
        sub.levels = sub_levels
        sub.render_levels = sub_levels
        bpy.ops.object.modifier_apply(modifier=sub.name)
    sol = obj.modifiers.new("SolidifyArmor", "SOLIDIFY")
    sol.thickness = thickness
    sol.offset = offset
    bpy.ops.object.modifier_apply(modifier=sol.name)


def _catmull_rom(pts: list[Vector], samples: int = 16) -> list[Vector]:
    if len(pts) < 2:
        return pts
    ext = [pts[0] + (pts[0] - pts[1])] + pts + [pts[-1] + (pts[-1] - pts[-2])]
    out: list[Vector] = []
    segs = len(pts) - 1
    for i in range(samples):
        t = (i / max(1, samples - 1)) * segs
        s = min(segs - 1, int(t))
        u = t - s
        p0, p1, p2, p3 = ext[s], ext[s + 1], ext[s + 2], ext[s + 3]
        u2 = u * u
        u3 = u2 * u
        pos = 0.5 * (
            (2.0 * p1)
            + (-p0 + p2) * u
            + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * u2
            + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * u3
        )
        out.append(pos)
    return out


def _sweep_tapered_tube(
    bm: bmesh.types.BMesh,
    spine: list[Vector],
    radii: list[float],
    segs: int = 12,
    cap_base: bool = True,
    cap_tip: bool = True,
) -> None:
    rings: list[list[bmesh.types.BMVert]] = []
    n = len(spine)
    for i, (pt, rad) in enumerate(zip(spine, radii)):
        if i == 0:
            tan = (spine[1] - spine[0]).normalized()
        elif i == n - 1:
            tan = (spine[-1] - spine[-2]).normalized()
        else:
            tan = (spine[i + 1] - spine[i - 1]).normalized()
        ref = Vector((0.0, 1.0, 0.0)) if abs(tan.y) < 0.85 else Vector((1.0, 0.0, 0.0))
        u_ax = ref.cross(tan).normalized()
        v_ax = tan.cross(u_ax).normalized()
        ring = []
        for s in range(segs):
            ang = (s / segs) * math.tau
            ring.append(bm.verts.new(pt + (u_ax * math.cos(ang) + v_ax * math.sin(ang)) * rad))
        rings.append(ring)
    for i in range(n - 1):
        for s in range(segs):
            sn = (s + 1) % segs
            bm.faces.new((rings[i][s], rings[i][sn], rings[i + 1][sn], rings[i + 1][s]))
    if cap_base and rings:
        bm.faces.new(list(reversed(rings[0])))
    if cap_tip and rings:
        bm.faces.new(rings[-1])


def _build_torso_no_sleeves_bvh(surface_obj: bpy.types.Object, z_min: float = 0.62, z_max: float = 1.32) -> BVHTree | None:
    """Build torso BVHTree including flared skirt (<= 0.24 m) while excluding wide sleeves (> 0.175 m above z=1.05)."""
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
            if fc.z < z_min or fc.z > z_max:
                continue
            max_x = 0.175 if fc.z > 1.05 else (0.24 if fc.z < 0.88 else 0.185)
            if abs(fc.x) > max_x:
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


def _torso_metrics(arm_obj: bpy.types.Object | None) -> dict[str, float]:
    if arm_obj is not None:
        eb = arm_obj.data.bones
        hips_z = float((arm_obj.matrix_world @ eb["Hips"].head_local).z) if "Hips" in eb else 0.77
        chest_z = float((arm_obj.matrix_world @ eb["Chest"].head_local).z) if "Chest" in eb else 0.99
        up_z = float((arm_obj.matrix_world @ eb["UpperChest"].head_local).z) if "UpperChest" in eb else 1.12
        neck_z = float((arm_obj.matrix_world @ eb["Neck"].head_local).z) if "Neck" in eb else 1.29
        shld_z = float((arm_obj.matrix_world @ eb["UpperArm.L"].head_local).z) if "UpperArm.L" in eb else 1.21
        shld_x = abs(float((arm_obj.matrix_world @ eb["UpperArm.L"].head_local).x)) if "UpperArm.L" in eb else 0.165
        return {
            "hips_z": hips_z,
            "chest_z": chest_z,
            "up_z": up_z,
            "neck_z": neck_z,
            "shld_z": shld_z,
            "shld_x": shld_x,
        }
    return {"hips_z": 0.77, "chest_z": 0.99, "up_z": 1.12, "neck_z": 1.29, "shld_z": 1.21, "shld_x": 0.165}


def _ray_torso(
    bvh: BVHTree | None,
    cx: float,
    cy: float,
    ang: float,
    z: float,
    off: float,
    fallback_rx: float = 0.145,
    fallback_ry: float = 0.115,
) -> tuple[Vector, Vector]:
    """Cast inward radial ray at angle `ang` (0=+X, pi/2=+Y back, 3pi/2=-Y front) onto torso BVHTree."""
    d = Vector((math.cos(ang), math.sin(ang), 0.0)).normalized()
    if bvh is not None:
        origin = Vector((cx, cy, z)) + d * 0.42
        loc, nrm, _fi, _dist = bvh.ray_cast(origin, -d, 0.42)
        if loc is not None and nrm is not None:
            n_out = nrm.normalized()
            if n_out.dot(d) < 0.0:
                n_out = -n_out
            return loc + d * off, n_out
        loc2, nrm2, _fi2, _d2 = bvh.find_nearest(Vector((cx, cy, z)) + d * 0.16)
        if loc2 is not None and nrm2 is not None:
            n_out = nrm2.normalized()
            if n_out.dot(d) < 0.0:
                n_out = -n_out
            return loc2 + d * off, n_out
    return Vector((cx + math.cos(ang) * (fallback_rx + off), cy + math.sin(ang) * (fallback_ry + off), z)), d


def build_plate_cuirass(
    body_obj: bpy.types.Object,
    tunic_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Armor_Cuirass",
) -> tuple[bpy.types.Object, bpy.types.Object, bpy.types.Object]:
    """Two-piece front breastplate + rear backplate + 2 waist faulds + shoulder & side leather straps + buckles.

    Returns `(cuirass_obj, straps_obj, trim_obj)`.
    """
    tm = _torso_metrics(arm_obj)
    src = tunic_obj if tunic_obj is not None else body_obj
    torso_bvh = _build_torso_no_sleeves_bvh(src, z_min=0.62, z_max=tm["neck_z"] + 0.04)

    # Compute torso centerline in XY from tunic vertices around waist
    mw_s = src.matrix_world
    w_pts = [mw_s @ v.co for v in src.data.vertices if abs((mw_s @ v.co).z - (tm["hips_z"] + 0.12)) < 0.08 and abs((mw_s @ v.co).x) < 0.18]
    cx = (sum(p.x for p in w_pts) / len(w_pts)) if w_pts else 0.0
    cy = (sum(p.y for p in w_pts) / len(w_pts)) if w_pts else 0.0

    bm = bmesh.new()
    bm_straps = bmesh.new()
    bm_trim = bmesh.new()

    z_bot = tm["hips_z"] + 0.068
    z_top = tm["neck_z"] - 0.055
    rows, cols = 10, 14

    def _build_plate(ang_start_deg: float, ang_end_deg: float, is_front: bool) -> None:
        grid: list[list[bmesh.types.BMVert]] = []
        for r in range(rows + 1):
            v = r / rows
            z = z_bot + (z_top - z_bot) * v
            lip = 0.0055 if (r == rows or r == 0) else 0.0
            row_v: list[bmesh.types.BMVert] = []
            for c in range(cols + 1):
                u = c / cols
                ang = math.radians(ang_start_deg + (ang_end_deg - ang_start_deg) * u)
                center_u = abs(u - 0.5) * 2.0  # 0 at center, 1 at side edge
                # Subtle front sternum V-keel ridge
                keel = (max(0.0, 1.0 - center_u / 0.45) * math.sin(v * math.pi) * 0.014) if is_front else 0.0
                # Slight neck scoop at top center
                z_mod = z - (max(0.0, 1.0 - center_u / 0.65) * 0.018 * (1.0 if is_front else 0.4) if v > 0.78 else 0.0)
                # Slightly flare chest plate outward over torso so tunic NEVER pokes through
                off = 0.015 + lip + keel + (0.003 * math.sin(v * math.pi))
                pt, _n = _ray_torso(torso_bvh, cx, cy, ang, z_mod, off)
                row_v.append(bm.verts.new(pt))
            grid.append(row_v)
        for r in range(rows):
            for c in range(cols):
                bm.faces.new((grid[r][c], grid[r][c + 1], grid[r + 1][c + 1], grid[r + 1][c]))

    # 1. Two separated plates leaving clean mid-axillary side openings for leather straps
    _build_plate(-146.0, -34.0, is_front=True)   # Front breastplate (-Y)
    _build_plate(34.0, 146.0, is_front=False)    # Rear backplate (+Y)

    # 2. Two clean overlapping waist fauld lames ending cleanly above the tunic skirt flare
    fauld_cols = 28
    for li in range(2):
        zt = tm["hips_z"] + 0.075 - li * 0.036
        zb = zt - 0.044
        l_top: list[bmesh.types.BMVert] = []
        l_bot: list[bmesh.types.BMVert] = []
        for c in range(fauld_cols):
            ang = (c / fauld_cols) * math.tau
            pt_t, _ = _ray_torso(torso_bvh, cx, cy, ang, zt, 0.018 + li * 0.0035)
            pt_b, _ = _ray_torso(torso_bvh, cx, cy, ang, zb, 0.024 + li * 0.0045)
            l_top.append(bm.verts.new(pt_t))
            l_bot.append(bm.verts.new(pt_b))
        for c in range(fauld_cols):
            cn = (c + 1) % fauld_cols
            bm.faces.new((l_bot[c], l_bot[cn], l_top[cn], l_top[c]))

    # 3. Over-the-shoulder leather linking straps + front brass buckles (2 straps)
    for sx in (-1.0, 1.0):
        sx_x = cx + sx * 0.086
        pts_s: list[Vector] = []
        nrms_s: list[Vector] = []
        # Front upper breastplate -> collarbone crest -> rear upper backplate
        steps = 12
        for k in range(steps):
            t = k / (steps - 1)
            ang = math.radians(-112.0 if sx < 0 else -68.0) if t < 0.5 else math.radians(112.0 if sx < 0 else 68.0)
            if t < 0.45:
                u = t / 0.45
                pz = (z_top - 0.035) + u * 0.055
                pt, nrm = _ray_torso(torso_bvh, cx, cy, ang, pz, 0.022)
                pt.x = sx_x
            elif t > 0.55:
                u = (t - 0.55) / 0.45
                pz = (z_top + 0.020) - u * 0.055
                pt, nrm = _ray_torso(torso_bvh, cx, cy, ang, pz, 0.022)
                pt.x = sx_x
            else:
                # Over top of shoulder between front & back plates
                u = (t - 0.45) / 0.10
                p_f, _ = _ray_torso(torso_bvh, cx, cy, math.radians(-112.0 if sx < 0 else -68.0), z_top + 0.020, 0.022)
                p_b, _ = _ray_torso(torso_bvh, cx, cy, math.radians(112.0 if sx < 0 else 68.0), z_top + 0.020, 0.022)
                pt = p_f.lerp(p_b, u) + Vector((0.0, 0.0, 0.034))
                pt.x = sx_x
                nrm = Vector((0.0, 0.0, 1.0))
            pts_s.append(pt)
            nrms_s.append(nrm)
        _add_flat_strap_strip(bm_straps, pts_s, nrms_s, width=0.028, thickness=0.006)
        # Beveled brass buckle on front chest upper strap
        b_pt = pts_s[1] + nrms_s[1] * 0.006
        _add_beveled_box(bm_trim, b_pt, (0.034, 0.012, 0.026), bevel=0.003)

    # 4. Side-torso leather buckle straps linking front & back plates (2 per side = 4 straps)
    for sx, ang_f, ang_b in ((1.0, -34.0, 34.0), (-1.0, -146.0, 146.0)):
        for z_strap in (tm["hips_z"] + 0.24, tm["hips_z"] + 0.14):
            pts_side: list[Vector] = []
            nrms_side: list[Vector] = []
            for k in range(8):
                t = k / 7.0
                if sx > 0:
                    ang = math.radians(ang_f + (ang_b - ang_f) * t)
                else:
                    # Wrap cleanly across -180/+180 (-146 -> -180/-180 -> -214 == 146)
                    ang = math.radians(ang_f - 68.0 * t)
                pt, nrm = _ray_torso(torso_bvh, cx, cy, ang, z_strap, 0.020)
                pts_side.append(pt)
                nrms_side.append(nrm)
            _add_flat_strap_strip(bm_straps, pts_side, nrms_side, width=0.024, thickness=0.006)
            mid_p = pts_side[len(pts_side) // 2] + nrms_side[len(nrms_side) // 2] * 0.006
            _add_beveled_box(bm_trim, mid_p, (0.012, 0.030, 0.026), bevel=0.003)

    # Subtle decorative front steel/brass rivets along breastplate rim & fauld
    for ix in range(-3, 4):
        ang = math.radians(-90.0 + ix * 12.0)
        loc_g, _ = _ray_torso(torso_bvh, cx, cy, ang, z_top - 0.035, 0.026)
        bmesh.ops.create_uvsphere(bm_trim, u_segments=6, v_segments=5, radius=0.0044, matrix=Matrix.Translation(loc_g))
    for ix in range(-2, 3):
        ang = math.radians(-90.0 + ix * 18.0)
        loc_f, _ = _ray_torso(torso_bvh, cx, cy, ang, tm["hips_z"] + 0.055, 0.026)
        bmesh.ops.create_uvsphere(bm_trim, u_segments=6, v_segments=5, radius=0.0042, matrix=Matrix.Translation(loc_f))

    bm.normal_update()
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    cuirass_obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(cuirass_obj)
    _apply_subsurf_solidify(cuirass_obj, sub_levels=1, thickness=0.0055, offset=1.0)
    cuirass_obj.data.materials.append(_make_armor_mat("StudioSteelPlateMat", (0.58, 0.62, 0.68, 1.0), roughness=0.26, metallic=0.88))

    straps_mesh = bpy.data.meshes.new("ArmorStraps_LeatherMesh")
    bm_straps.to_mesh(straps_mesh)
    bm_straps.free()
    for p in straps_mesh.polygons:
        p.use_smooth = True
    straps_obj = bpy.data.objects.new("ArmorStraps_Leather", straps_mesh)
    bpy.context.scene.collection.objects.link(straps_obj)
    straps_obj.data.materials.append(_make_armor_mat("StudioLeatherStrapMat", (0.28, 0.20, 0.14, 1.0), roughness=0.58, metallic=0.0))

    trim_mesh = bpy.data.meshes.new(f"{name}RivetsMesh")
    bm_trim.to_mesh(trim_mesh)
    bm_trim.free()
    for p in trim_mesh.polygons:
        p.use_smooth = True
    trim_obj = bpy.data.objects.new(f"{name}Trim", trim_mesh)
    bpy.context.scene.collection.objects.link(trim_obj)
    trim_obj.data.materials.append(_make_armor_mat("StudioBrassTrimMat", (0.76, 0.62, 0.30, 1.0), roughness=0.30, metallic=0.90))

    for obj in (cuirass_obj, straps_obj, trim_obj):
        transfer_body_weights(obj, body_obj, arm_obj, max_influences=4)
        _restrict_weights_to_bones(obj, ("Hips", "Spine", "Chest", "UpperChest"), "Chest")
    return cuirass_obj, straps_obj, trim_obj


def build_layered_plate_pauldrons(
    body_obj: bpy.types.Object,
    support_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Spaulders_Armor",
) -> bpy.types.Object:
    """Heavy 3-lame overlapping domed medieval steel shoulder pauldrons ray-cast proud outside tunic sleeves."""
    tgt = support_obj if support_obj is not None else body_obj
    sup_bvh = _build_region_bvh(tgt, z_min=1.00, z_max=1.35, abs_x_max=0.34)
    bm = bmesh.new()

    for sx, bn in ((1.0, "UpperArm.L"), (-1.0, "UpperArm.R")):
        if arm_obj is not None and bn in arm_obj.data.bones:
            sh = arm_obj.matrix_world @ arm_obj.data.bones[bn].head_local
        else:
            sh = Vector((sx * 0.165, -0.02, 1.21))

        # 3 bold overlapping domed steel lames (top cap -> mid lame -> lower deltoid guard)
        for plate_idx, (z_off, span_y, span_x, dz_drop, clr) in enumerate((
            (0.056, 0.095, 0.088, 0.056, 0.017),
            (0.018, 0.090, 0.094, 0.058, 0.014),
            (-0.022, 0.080, 0.092, 0.052, 0.012),
        )):
            rows, cols = 6, 12
            pgrid: list[list[bmesh.types.BMVert]] = []
            for r in range(rows + 1):
                tv = r / rows
                row_v = []
                for c in range(cols + 1):
                    tu = (c / cols) * 2.0 - 1.0
                    ang = tu * math.radians(68.0)
                    y = sh.y + math.sin(ang) * span_y * (0.85 + 0.24 * tv)
                    x = sh.x + sx * (-0.015 + tv * span_x * math.cos(ang * 0.42))
                    lip = 0.006 if r == rows else 0.0
                    z = sh.z + z_off - (tv ** 1.25) * dz_drop - (tu * tu) * 0.014
                    param_pt = Vector((x + sx * lip, y, z))
                    # Ray-cast outward from shoulder joint center onto tunic sleeve to stay strictly proud!
                    dir_out = param_pt - sh
                    if dir_out.length < 1e-4:
                        dir_out = Vector((sx * 0.8, 0.0, 0.6)).normalized()
                    else:
                        dir_out.normalize()
                    pt = param_pt
                    if sup_bvh is not None:
                        hit_loc, _n, _fi, _d = sup_bvh.ray_cast(sh + dir_out * 0.28, -dir_out, 0.28)
                        if hit_loc is not None:
                            min_r = (hit_loc - sh).length + clr + lip
                            if (pt - sh).length < min_r:
                                pt = sh + dir_out * min_r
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
    _apply_subsurf_solidify(obj, sub_levels=1, thickness=0.0055, offset=1.0)
    obj.data.materials.append(_make_armor_mat("StudioSteelPlateMat", (0.58, 0.62, 0.68, 1.0), roughness=0.26, metallic=0.88))
    transfer_body_weights(obj, body_obj, arm_obj, max_influences=4)
    return obj


def build_horned_spangenhelm(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    hair_obj: bpy.types.Object | None = None,
    name_helm: str = "Headgear_Helm",
    name_horns: str = "Headgear_Horns",
) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Open-faced Nordic spangenhelm ray-cast strictly outside cranial BVHTree + welded curved horns."""
    sk = _skull_metrics(body_obj, arm_obj)
    hc: Vector = sk["center"]  # type: ignore[assignment]
    rx = max(0.080, float(sk["rx"]))
    ry = max(0.092, float(sk["ry"]))
    rz = max(0.100, float(sk["rz"]))
    neck_z = float(sk["neck_z"])
    eye_z = float(sk["eye_z"])
    chin_z = float(sk["chin_z"])

    skull_bvh = _build_region_bvh(body_obj, z_min=neck_z + 0.02, z_max=hc.z + rz + 0.06, abs_x_max=0.115)

    h_rx = rx + 0.026
    h_ry = ry + 0.028
    h_rz = rz * 0.98 + 0.026
    brow_z = eye_z + 0.036

    bm = bmesh.new()
    rows, cols = 12, 32
    rings: list[list[bmesh.types.BMVert]] = []
    for r in range(rows + 1):
        v = r / rows
        lat = v * math.pi * 0.49
        ring: list[bmesh.types.BMVert] = []
        for c in range(cols):
            ang = (c / cols) * math.tau
            ca, sa = math.cos(ang), math.sin(ang)
            cl, sl = math.cos(lat), math.sin(lat)

            base_z = brow_z
            flare = 0.0
            if sa < -0.25:
                front_t = max(0.0, -sa - 0.25) / 0.75
                base_z = brow_z + 0.006 * (1.0 - front_t) - 0.009 * (front_t ** 2.0)
            elif abs(ca) > 0.65 and sa < 0.35:
                chk = ((abs(ca) - 0.65) / 0.35) * (1.0 - max(0.0, sa) / 0.35)
                base_z = brow_z - chk * (brow_z - chin_z - 0.010)
                flare = chk * 0.009
            elif sa >= 0.25:
                bk = (sa - 0.25) / 0.75
                base_z = brow_z - bk * 0.082
                flare = bk * 0.008

            z_dome = hc.z + sl * h_rz + (0.016 * (1.0 - v) if r == 0 else 0.0)
            z = base_z * ((1.0 - v) ** 1.35) + z_dome * (1.0 - (1.0 - v) ** 1.35)
            crest = max(0.0, 1.0 - abs(ca) / 0.16) * (0.012 * math.sin(v * math.pi * 0.85))
            band = 0.006 if r <= 1 else 0.0

            pt = Vector((
                hc.x + ca * cl * (h_rx + band + flare * (1.0 - v)),
                hc.y + sa * cl * (h_ry + band + flare * (1.0 - v)),
                z + crest,
            ))

            # Enforce strict +24 mm cranial clearance over EVERY skull vertex so ZERO skin pokes through!
            if skull_bvh is not None:
                d_out = pt - hc
                if d_out.length > 1e-4:
                    d_out.normalize()
                    hit_loc, _n, _fi, _d = skull_bvh.ray_cast(hc + d_out * 0.26, -d_out, 0.26)
                    if hit_loc is not None:
                        req_clr = 0.014 if (abs(ca) > 0.65 and sa < 0.35 and v < 0.35) else 0.024
                        min_r = (hit_loc - hc).length + req_clr + band + crest * 0.5
                        if (pt - hc).length < min_r:
                            pt = hc + d_out * min_r
            ring.append(bm.verts.new(pt))
        rings.append(ring)

    for r in range(rows):
        for c in range(cols):
            cn = (c + 1) % cols
            bm.faces.new((rings[r][c], rings[r][cn], rings[r + 1][cn], rings[r + 1][c]))
    apex = bm.verts.new(Vector((hc.x, hc.y, hc.z + h_rz + 0.026)))
    for c in range(cols):
        cn = (c + 1) % cols
        bm.faces.new((rings[-1][c], rings[-1][cn], apex))

    bm.normal_update()
    helm_mesh = bpy.data.meshes.new(f"{name_helm}Mesh")
    bm.to_mesh(helm_mesh)
    bm.free()
    for p in helm_mesh.polygons:
        p.use_smooth = True
    helm_obj = bpy.data.objects.new(name_helm, helm_mesh)
    bpy.context.scene.collection.objects.link(helm_obj)
    _apply_subsurf_solidify(helm_obj, sub_levels=1, thickness=0.0055, offset=1.0)

    # Welded horn sockets & curved bone horns anchored directly into finished steel shell
    bpy.context.view_layer.update()
    helm_bvh = _build_region_bvh(helm_obj, z_min=brow_z, z_max=hc.z + h_rz + 0.06, abs_x_max=0.20)
    bm_helm = bmesh.new()
    bm_helm.from_mesh(helm_obj.data)
    bm_h = bmesh.new()

    for sx in (-1.0, 1.0):
        probe_o = Vector((hc.x + sx * 0.30, hc.y - 0.008, brow_z + 0.056))
        ray_d = Vector((-sx, 0.0, 0.0))
        hit_loc, hit_nrm = None, None
        if helm_bvh is not None:
            hit_loc, hit_nrm, _fi, _d = helm_bvh.ray_cast(probe_o, ray_d, 0.30)
        if hit_loc is not None and hit_nrm is not None:
            n_out = hit_nrm.normalized()
            if n_out.x * sx < 0.0:
                n_out = -n_out
            p_socket = hit_loc - n_out * 0.008
        else:
            n_out = Vector((sx * 0.94, -0.14, 0.28)).normalized()
            p_socket = Vector((hc.x + sx * h_rx * 0.92, hc.y - 0.010, brow_z + 0.056))

        rot = Vector((0.0, 0.0, 1.0)).rotation_difference(n_out).to_matrix().to_4x4()
        bmesh.ops.create_cone(
            bm_helm, cap_ends=True, cap_tris=False, segments=14,
            radius1=0.025, radius2=0.020, depth=0.026,
            matrix=Matrix.Translation(p_socket + n_out * 0.008) @ rot,
        )

        # Start horn 10 mm INSIDE collar socket so zero floating gap is ever possible!
        h_base = p_socket - n_out * 0.004
        ctrl = [
            h_base,
            h_base + Vector((sx * 0.056, -0.012, 0.014)),
            h_base + Vector((sx * 0.088, -0.032, 0.066)),
            h_base + Vector((sx * 0.062, -0.044, 0.132)),
        ]
        spine = _catmull_rom(ctrl, samples=16)
        radii = [0.020 * ((1.0 - (i / 15.0) * 0.88) ** 0.85) for i in range(16)]
        _sweep_tapered_tube(bm_h, spine, radii, segs=12, cap_base=True, cap_tip=True)

    bm_helm.normal_update()
    bm_helm.to_mesh(helm_obj.data)
    bm_helm.free()
    for p in helm_obj.data.polygons:
        p.use_smooth = True
    helm_obj.data.materials.append(_make_armor_mat("StudioSteelPlateMat", (0.58, 0.62, 0.68, 1.0), roughness=0.26, metallic=0.88))

    bm_h.normal_update()
    horns_mesh = bpy.data.meshes.new(f"{name_horns}Mesh")
    bm_h.to_mesh(horns_mesh)
    bm_h.free()
    for p in horns_mesh.polygons:
        p.use_smooth = True
    horns_obj = bpy.data.objects.new(name_horns, horns_mesh)
    bpy.context.scene.collection.objects.link(horns_obj)
    horns_obj.data.materials.append(_make_armor_mat("StudioBoneHornMat", (0.78, 0.72, 0.58, 1.0), roughness=0.44, metallic=0.0))

    if arm_obj is not None and "Head" in arm_obj.data.bones:
        for obj in (helm_obj, horns_obj):
            obj.vertex_groups.clear()
            vg = obj.vertex_groups.new(name="Head")
            vg.add([v.index for v in obj.data.vertices], 1.0, "REPLACE")
            obj.parent = arm_obj
            amod = obj.modifiers.new("Armature", "ARMATURE")
            amod.object = arm_obj

    return helm_obj, horns_obj


def build_plate_vambraces(
    body_obj: bpy.types.Object,
    bracers_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Armor_Vambraces",
) -> bpy.types.Object:
    """Sculpted steel forearm vambrace plates wrapped outside bracers_obj, weighted to LowerArm.L/.R."""
    bm = bmesh.new()
    src = bracers_obj if bracers_obj is not None else body_obj
    mw = src.matrix_world
    inv = mw.inverted()

    for sfx in ("L", "R"):
        bn = f"LowerArm.{sfx}"
        if arm_obj is None or bn not in arm_obj.data.bones:
            continue
        b = arm_obj.data.bones[bn]
        p0 = arm_obj.matrix_world @ b.head_local
        p1 = arm_obj.matrix_world @ b.tail_local
        axis = (p1 - p0).normalized()
        length = (p1 - p0).length
        ref = Vector((0.0, 0.0, 1.0)) if abs(axis.z) < 0.85 else Vector((1.0, 0.0, 0.0))
        u_ax = ref.cross(axis).normalized()
        v_ax = axis.cross(u_ax).normalized()

        rows, cols = 6, 12
        rings: list[list[bmesh.types.BMVert]] = []
        for r in range(rows + 1):
            t = 0.24 + (r / rows) * 0.66
            c_pt = p0 + axis * (t * length)
            lip = 0.0045 if (r == 0 or r == rows) else 0.0
            ring = []
            for c in range(cols):
                ang = (c / cols) * math.tau
                d = (u_ax * math.cos(ang) + v_ax * math.sin(ang)).normalized()
                probe = c_pt + d * 0.075
                hit, loc, nrm, _ = src.closest_point_on_mesh(inv @ probe)
                if hit and (mw @ loc - c_pt).length < 0.075:
                    wloc = mw @ loc
                    wnrm = (mw.to_3x3() @ nrm).normalized()
                    if wnrm.dot(d) < 0.0:
                        wnrm = -wnrm
                    pt = wloc + wnrm * (0.0055 + lip)
                else:
                    pt = c_pt + d * (0.036 + lip)
                ring.append(bm.verts.new(pt))
            rings.append(ring)
        for r in range(rows):
            for c in range(cols):
                cn = (c + 1) % cols
                bm.faces.new((rings[r][c], rings[r][cn], rings[r + 1][cn], rings[r + 1][c]))

    bm.normal_update()
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    _apply_subsurf_solidify(obj, sub_levels=0, thickness=0.0042, offset=1.0)
    obj.data.materials.append(_make_armor_mat("StudioSteelPlateMat", (0.58, 0.62, 0.68, 1.0), roughness=0.26, metallic=0.88))
    transfer_body_weights(obj, body_obj, arm_obj, max_influences=4)
    _restrict_weights_to_bones(obj, ("LowerArm.L", "LowerArm.R"), "LowerArm.R")
    return obj


def build_plate_greaves_and_kneecops(
    body_obj: bpy.types.Object,
    boots_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Armor_Greaves",
    trousers_obj: bpy.types.Object | None = None,
) -> tuple[bpy.types.Object, bpy.types.Object, bpy.types.Object]:
    """Conformal steel shin greaves, tightly seated kneecops, and rear ankle + calf retention straps.

    Returns `(greaves_obj, greave_straps_obj, greave_buckles_obj)`.
    """
    bm = bmesh.new()
    bm_straps = bmesh.new()
    bm_buckles = bmesh.new()

    src_boot = boots_obj if boots_obj is not None else body_obj
    mw_b = src_boot.matrix_world
    inv_b = mw_b.inverted()
    src_leg = trousers_obj if trousers_obj is not None else body_obj
    mw_l = src_leg.matrix_world
    inv_l = mw_l.inverted()

    for sx, sfx in ((1.0, "L"), (-1.0, "R")):
        if arm_obj is not None and f"LowerLeg.{sfx}" in arm_obj.data.bones:
            kb = arm_obj.data.bones[f"LowerLeg.{sfx}"]
            knee_p = arm_obj.matrix_world @ kb.head_local
            ankle_p = arm_obj.matrix_world @ kb.tail_local
        else:
            knee_p = Vector((sx * 0.092, 0.0, 0.41))
            ankle_p = Vector((sx * 0.092, 0.0, 0.09))

        # 1. Shin greave front/side wrap (from ankle up to below knee)
        rows, cols = 8, 10
        grid: list[list[bmesh.types.BMVert]] = []
        for r in range(rows + 1):
            tv = r / rows
            z = ankle_p.z + 0.025 + tv * (knee_p.z - ankle_p.z - 0.055)
            cx = ankle_p.x * (1.0 - tv) + knee_p.x * tv
            cy = ankle_p.y * (1.0 - tv) + knee_p.y * tv
            lip = 0.004 if (r == 0 or r == rows) else 0.0
            row_v = []
            for c in range(cols + 1):
                tu = (c / cols) * 2.0 - 1.0
                ang = tu * math.radians(102.0)
                dx, dy = math.sin(ang), -math.cos(ang)
                probe = Vector((cx + dx * 0.11, cy + dy * 0.11, z))
                tgt_o, t_mw, t_inv = (src_boot, mw_b, inv_b) if z < 0.345 else (src_leg, mw_l, inv_l)
                hit, loc, nrm, _ = tgt_o.closest_point_on_mesh(t_inv @ probe)
                if hit and abs((t_mw @ loc).z - z) < 0.05:
                    wloc = t_mw @ loc
                    wnrm = (t_mw.to_3x3() @ nrm).normalized()
                    if wnrm.dot(Vector((dx, dy, 0.0))) < 0.0:
                        wnrm = -wnrm
                    keel = max(0.0, 1.0 - abs(tu) / 0.28) * 0.008
                    pt = wloc + wnrm * (0.006 + lip + keel)
                else:
                    pt = Vector((cx + dx * (0.056 + lip), cy + dy * (0.056 + lip), z))
                row_v.append(bm.verts.new(pt))
            grid.append(row_v)
        for r in range(rows):
            for c in range(cols):
                bm.faces.new((grid[r][c], grid[r][c + 1], grid[r + 1][c + 1], grid[r + 1][c]))

        # 2. Tightly seated diamond-ridged poleyn kneecop projected onto knee surface
        k_rows, k_cols = 5, 7
        kgrid: list[list[bmesh.types.BMVert]] = []
        for r in range(k_rows + 1):
            tv = (r / k_rows) * 2.0 - 1.0
            row_v = []
            for c in range(k_cols + 1):
                tu = (c / k_cols) * 2.0 - 1.0
                ang = tu * math.radians(66.0)
                dx, dy = math.sin(ang), -math.cos(ang)
                z = knee_p.z + tv * 0.044
                probe = Vector((knee_p.x + dx * 0.14, knee_p.y + dy * 0.14, z))
                hit, loc, nrm, _ = src_leg.closest_point_on_mesh(inv_l @ probe)
                ridge = max(0.0, 1.0 - abs(tu) / 0.28) * 0.009
                if hit and abs((mw_l @ loc).z - z) < 0.05:
                    wloc = mw_l @ loc
                    wnrm = (mw_l.to_3x3() @ nrm).normalized()
                    if wnrm.dot(Vector((dx, dy, 0.0))) < 0.0:
                        wnrm = -wnrm
                    pt = wloc + wnrm * (0.009 + ridge)
                else:
                    pt = Vector((knee_p.x + dx * (0.054 + ridge), knee_p.y + dy * (0.054 + ridge), z))
                row_v.append(bm.verts.new(pt))
            kgrid.append(row_v)
        for r in range(k_rows):
            for c in range(k_cols):
                if sx > 0:
                    bm.faces.new((kgrid[r][c], kgrid[r][c + 1], kgrid[r + 1][c + 1], kgrid[r + 1][c]))
                else:
                    bm.faces.new((kgrid[r][c], kgrid[r + 1][c], kgrid[r + 1][c + 1], kgrid[r][c + 1]))

        # 3. Rear leather retention straps at ankle and upper calf + outer brass buckle
        for z_strap in (ankle_p.z + 0.055, knee_p.z - 0.085):
            tv = max(0.0, min(1.0, (z_strap - ankle_p.z) / max(0.05, knee_p.z - ankle_p.z)))
            cx = ankle_p.x * (1.0 - tv) + knee_p.x * tv
            cy = ankle_p.y * (1.0 - tv) + knee_p.y * tv
            tgt_o, t_mw, t_inv = (src_boot, mw_b, inv_b) if z_strap < 0.345 else (src_leg, mw_l, inv_l)
            pts_st: list[Vector] = []
            nrms_st: list[Vector] = []
            for k in range(13):
                u = k / 12.0
                # Sweep cleanly around back (+Y, 180 deg) from inner (-102 deg) to outer (+102 deg)
                ang = math.radians(102.0 + u * 156.0)
                dx, dy = math.sin(ang), -math.cos(ang)
                probe = Vector((cx + dx * 0.12, cy + dy * 0.12, z_strap))
                hit, loc, nrm, _ = tgt_o.closest_point_on_mesh(t_inv @ probe)
                if hit and abs((t_mw @ loc).z - z_strap) < 0.05:
                    wloc = t_mw @ loc
                    wnrm = (t_mw.to_3x3() @ nrm).normalized()
                    if wnrm.dot(Vector((dx, dy, 0.0))) < 0.0:
                        wnrm = -wnrm
                    pts_st.append(wloc + wnrm * 0.006)
                    nrms_st.append(wnrm)
                else:
                    pts_st.append(Vector((cx + dx * 0.058, cy + dy * 0.058, z_strap)))
                    nrms_st.append(Vector((dx, dy, 0.0)).normalized())
            _add_flat_strap_strip(bm_straps, pts_st, nrms_st, width=0.022, thickness=0.0055)
            # Small outer brass buckle near the lateral edge
            b_idx = 1 if sx > 0 else (len(pts_st) - 2)
            _add_beveled_box(bm_buckles, pts_st[b_idx] + nrms_st[b_idx] * 0.005, (0.010, 0.022, 0.024), bevel=0.0025)

    bm.normal_update()
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    greaves_obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(greaves_obj)
    _apply_subsurf_solidify(greaves_obj, sub_levels=1, thickness=0.0045, offset=1.0)
    greaves_obj.data.materials.append(_make_armor_mat("StudioSteelPlateMat", (0.58, 0.62, 0.68, 1.0), roughness=0.26, metallic=0.88))

    st_mesh = bpy.data.meshes.new("GreaveStraps_LeatherMesh")
    bm_straps.to_mesh(st_mesh)
    bm_straps.free()
    for p in st_mesh.polygons:
        p.use_smooth = True
    straps_obj = bpy.data.objects.new("GreaveStraps_Leather", st_mesh)
    bpy.context.scene.collection.objects.link(straps_obj)
    straps_obj.data.materials.append(_make_armor_mat("StudioLeatherStrapMat", (0.28, 0.20, 0.14, 1.0), roughness=0.58, metallic=0.0))

    bk_mesh = bpy.data.meshes.new("GreaveBuckles_TrimMesh")
    bm_buckles.to_mesh(bk_mesh)
    bm_buckles.free()
    for p in bk_mesh.polygons:
        p.use_smooth = True
    buckles_obj = bpy.data.objects.new("GreaveBuckles_Trim", bk_mesh)
    bpy.context.scene.collection.objects.link(buckles_obj)
    buckles_obj.data.materials.append(_make_armor_mat("StudioBrassTrimMat", (0.76, 0.62, 0.30, 1.0), roughness=0.30, metallic=0.90))

    transfer_body_weights(greaves_obj, body_obj, arm_obj, max_influences=4)
    for o in (straps_obj, buckles_obj):
        transfer_body_weights(o, body_obj, arm_obj, max_influences=4)
        _restrict_weights_to_bones(o, ("LowerLeg.L", "LowerLeg.R"), "LowerLeg.R")
    return greaves_obj, straps_obj, buckles_obj


def build_broadsword_mesh(name: str = "RightBroadswordMesh") -> bpy.types.Mesh:
    """Fullered double-edged broadsword aligned with WeaponSocket +Y (~0.85 m total length)."""
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=10,
        radius1=0.013, radius2=0.012, depth=0.130,
        matrix=Matrix.Rotation(math.pi * 0.5, 4, "X"),
    )
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=12,
        radius1=0.025, radius2=0.025, depth=0.018,
        matrix=Matrix.Translation((0.0, -0.082, 0.0)) @ Matrix.Rotation(math.pi * 0.5, 4, "Y"),
    )
    _add_beveled_box(bm, Vector((0.0, 0.070, 0.0)), (0.026, 0.018, 0.175), bevel=0.004)
    secs = [
        (0.076, 0.011, 0.036),
        (0.320, 0.0095, 0.033),
        (0.560, 0.0075, 0.026),
        (0.685, 0.0048, 0.015),
        (0.745, 0.0014, 0.003),
    ]
    rings = []
    for y, hw, hh in secs:
        rings.append([
            bm.verts.new(Vector((hw, y, 0.0))),
            bm.verts.new(Vector((0.0, y, hh))),
            bm.verts.new(Vector((-hw, y, 0.0))),
            bm.verts.new(Vector((0.0, y, -hh))),
        ])
    for i in range(len(rings) - 1):
        for j in range(4):
            jn = (j + 1) % 4
            bm.faces.new((rings[i][j], rings[i][jn], rings[i + 1][jn], rings[i + 1][j]))
    bm.faces.new(rings[-1])
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = False
    return mesh


def build_broadsword_scabbard_mesh(name: str = "RightScabbardMesh") -> bpy.types.Mesh:
    """Tapered broadsword scabbard aligned with SheathSocket +Y (stays well clear of floor)."""
    bm = bmesh.new()
    secs = [
        (-0.02, 0.016, 0.044),
        (0.24, 0.014, 0.038),
        (0.46, 0.011, 0.028),
        (0.52, 0.008, 0.016),
    ]
    rings = []
    for y, hx, hz in secs:
        rings.append([
            bm.verts.new(Vector((hx, y, hz))),
            bm.verts.new(Vector((-hx, y, hz))),
            bm.verts.new(Vector((-hx, y, -hz))),
            bm.verts.new(Vector((hx, y, -hz))),
        ])
    for i in range(len(rings) - 1):
        for j in range(4):
            jn = (j + 1) % 4
            bm.faces.new((rings[i][j], rings[i][jn], rings[i + 1][jn], rings[i + 1][j]))
    bm.faces.new(list(reversed(rings[0])))
    bm.faces.new(rings[-1])
    _add_beveled_box(bm, Vector((0.0, -0.028, 0.0)), (0.024, 0.016, 0.145), bevel=0.003)
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=8,
        radius1=0.012, radius2=0.011, depth=0.105,
        matrix=Matrix.Translation((0.0, -0.088, 0.0)) @ Matrix.Rotation(math.pi * 0.5, 4, "X"),
    )
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=10,
        radius1=0.022, radius2=0.022, depth=0.015,
        matrix=Matrix.Translation((0.0, -0.146, 0.0)) @ Matrix.Rotation(math.pi * 0.5, 4, "Y"),
    )
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def build_round_shield_meshes(
    name_body: str = "LeftShieldRoundMesh",
    name_rim: str = "LeftShieldRimMesh",
    radius: float = 0.22,
) -> tuple[bpy.types.Mesh, bpy.types.Mesh]:
    """Convex oak-plank round shield body + steel rim ring, perimeter rivets & domed boss."""
    bm_body = bmesh.new()
    bm_rim = bmesh.new()

    segs = 28
    offset = Vector((0.042, 0.065, 0.0))
    front_ring = []
    back_ring = []
    for i in range(segs):
        ang = (i / segs) * math.tau
        cy, cz = math.cos(ang) * radius, math.sin(ang) * radius
        front_ring.append(bm_body.verts.new(offset + Vector((0.018, cy, cz))))
        back_ring.append(bm_body.verts.new(offset + Vector((-0.008, cy, cz))))
    center_f = bm_body.verts.new(offset + Vector((0.030, 0.0, 0.0)))
    center_b = bm_body.verts.new(offset + Vector((-0.006, 0.0, 0.0)))
    for i in range(segs):
        inext = (i + 1) % segs
        bm_body.faces.new((center_f, front_ring[i], front_ring[inext]))
        bm_body.faces.new((center_b, back_ring[inext], back_ring[i]))
        bm_body.faces.new((front_ring[i], back_ring[i], back_ring[inext], front_ring[inext]))
    _add_beveled_box(bm_body, Vector((0.014, 0.0, 0.0)), (0.044, 0.032, 0.024), bevel=0.004)
    _add_beveled_box(bm_body, Vector((0.026, 0.095, 0.0)), (0.018, 0.028, 0.145), bevel=0.003)

    r_in = radius - 0.016
    r_out = radius + 0.010
    rf_i, rf_o, rb_i, rb_o = [], [], [], []
    for i in range(segs):
        ang = (i / segs) * math.tau
        cy, cz = math.cos(ang), math.sin(ang)
        rf_i.append(bm_rim.verts.new(offset + Vector((0.026, cy * r_in, cz * r_in))))
        rf_o.append(bm_rim.verts.new(offset + Vector((0.024, cy * r_out, cz * r_out))))
        rb_o.append(bm_rim.verts.new(offset + Vector((-0.012, cy * r_out, cz * r_out))))
        rb_i.append(bm_rim.verts.new(offset + Vector((-0.012, cy * r_in, cz * r_in))))
    for i in range(segs):
        inext = (i + 1) % segs
        bm_rim.faces.new((rf_i[i], rf_o[i], rf_o[inext], rf_i[inext]))
        bm_rim.faces.new((rf_o[i], rb_o[i], rb_o[inext], rf_o[inext]))
        bm_rim.faces.new((rb_o[i], rb_i[i], rb_i[inext], rb_o[inext]))
        bm_rim.faces.new((rb_i[i], rf_i[i], rf_i[inext], rb_i[inext]))
    for i in range(12):
        ang = (i / 12.0) * math.tau
        rp = offset + Vector((0.028, math.cos(ang) * (radius - 0.004), math.sin(ang) * (radius - 0.004)))
        bmesh.ops.create_uvsphere(bm_rim, u_segments=6, v_segments=5, radius=0.0065, matrix=Matrix.Translation(rp))
    bmesh.ops.create_uvsphere(
        bm_rim, u_segments=14, v_segments=10, radius=0.056,
        matrix=Matrix.Translation(offset + Vector((0.030, 0.0, 0.0))) @ Matrix.Diagonal((0.58, 1.0, 1.0, 1.0)),
    )
    for i in range(6):
        ang = (i / 6.0) * math.tau
        bp = offset + Vector((0.030, math.cos(ang) * 0.068, math.sin(ang) * 0.068))
        bmesh.ops.create_uvsphere(bm_rim, u_segments=6, v_segments=5, radius=0.0055, matrix=Matrix.Translation(bp))

    bm_body.normal_update()
    mesh_body = bpy.data.meshes.new(name_body)
    bm_body.to_mesh(mesh_body)
    bm_body.free()
    for p in mesh_body.polygons:
        p.use_smooth = False

    bm_rim.normal_update()
    mesh_rim = bpy.data.meshes.new(name_rim)
    bm_rim.to_mesh(mesh_rim)
    bm_rim.free()
    for p in mesh_rim.polygons:
        p.use_smooth = True

    return mesh_body, mesh_rim


def build_plumed_armet_helm(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    name_helm: str = "Headgear_Helm",
    name_plume: str = "Cloak_Plume",
) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Closed medieval armet/great-helm with pointed visor, eye slit, breather ribs & sweeping plume."""
    sk = _skull_metrics(body_obj, arm_obj)
    hc: Vector = sk["center"]  # type: ignore[assignment]
    rx = max(0.080, float(sk["rx"]))
    ry = max(0.092, float(sk["ry"]))
    rz = max(0.100, float(sk["rz"]))
    neck_z = float(sk["neck_z"])
    eye_z = float(sk["eye_z"])
    chin_z = float(sk["chin_z"])

    skull_bvh = _build_region_bvh(body_obj, z_min=neck_z + 0.01, z_max=hc.z + rz + 0.06, abs_x_max=0.12)

    h_rx = rx + 0.025
    h_ry = ry + 0.028
    h_rz = rz * 0.98 + 0.026
    bot_z = chin_z - 0.004
    top_z = hc.z + h_rz + 0.008

    bm = bmesh.new()
    rows, cols = 14, 32
    rings: list[list[bmesh.types.BMVert]] = []
    for r in range(rows + 1):
        v = r / rows  # 0=collar/chin .. 1=crown
        # Smooth dome rounding toward top
        dome_t = max(0.0, (v - 0.42) / 0.58)
        lat = dome_t * math.pi * 0.49
        cl, sl = math.cos(lat), math.sin(lat)
        z = bot_z + (top_z - bot_z) * (v if v <= 0.42 else 0.42 + sl * 0.58)
        ring: list[bmesh.types.BMVert] = []
        for c in range(cols):
            ang = (c / cols) * math.tau
            ca, sa = math.cos(ang), math.sin(ang)

            # Pointed visor prow in front (-Y) around eye-to-chin level
            prow = 0.0
            if sa < -0.15 and v < 0.68:
                front_t = (-sa - 0.15) / 0.85
                v_env = math.sin(min(1.0, v / 0.68) * math.pi)
                prow = 0.032 * (front_t ** 1.6) * v_env

            # Subtle recessed horizontal eye slit band around eye_z
            slit_recess = 0.0
            if sa < -0.35 and abs(z - eye_z) < 0.013:
                slit_recess = -0.008 * ((-sa - 0.35) / 0.65)

            # Central crown comb ridge
            crest = max(0.0, 1.0 - abs(ca) / 0.14) * (0.016 * math.sin(max(0.0, v - 0.25) / 0.75 * math.pi))

            # Keep bottom collar rim open enough to clear neck/jaw during forward run lean
            tuck = 1.00 if r == 0 else (1.02 if r == 1 else 1.0)

            pt = Vector((
                hc.x + ca * cl * h_rx * tuck,
                hc.y + sa * cl * (h_ry * tuck + prow + slit_recess),
                z + crest,
            ))

            if skull_bvh is not None:
                d_out = pt - hc
                if d_out.length > 1e-4:
                    d_out.normalize()
                    hl, _, _, _ = skull_bvh.ray_cast(hc + d_out * 0.28, -d_out, 0.28)
                    if hl is not None:
                        min_r = (hl - hc).length + 0.028 + max(0.0, prow * 0.5) + crest * 0.5
                        if (pt - hc).length < min_r:
                            pt = hc + d_out * min_r
            ring.append(bm.verts.new(pt))
        rings.append(ring)

    for r in range(rows):
        for c in range(cols):
            cn = (c + 1) % cols
            bm.faces.new((rings[r][c], rings[r][cn], rings[r + 1][cn], rings[r + 1][c]))
    apex = bm.verts.new(Vector((hc.x, hc.y, top_z + 0.018)))
    for c in range(cols):
        cn = (c + 1) % cols
        bm.faces.new((rings[-1][c], rings[-1][cn], apex))

    # 4 vertical raised breather ribs on lower front visor
    for ox in (-0.036, -0.014, 0.014, 0.036):
        ry_rib = hc.y - h_ry - 0.020 + abs(ox) * 0.25
        rz_rib = (eye_z + bot_z) * 0.5
        _add_beveled_box(bm, Vector((hc.x + ox, ry_rib, rz_rib)), (0.008, 0.012, max(0.032, eye_z - bot_z - 0.022)), bevel=0.002)

    # Welded crown plume socket
    sock_p = Vector((hc.x, hc.y + 0.010, top_z + 0.016))
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=12,
        radius1=0.022, radius2=0.016, depth=0.028,
        matrix=Matrix.Translation(sock_p),
    )

    bm.normal_update()
    helm_mesh = bpy.data.meshes.new(f"{name_helm}Mesh")
    bm.to_mesh(helm_mesh)
    bm.free()
    for p in helm_mesh.polygons:
        p.use_smooth = True
    helm_obj = bpy.data.objects.new(name_helm, helm_mesh)
    bpy.context.scene.collection.objects.link(helm_obj)
    _apply_subsurf_solidify(helm_obj, sub_levels=1, thickness=0.005, offset=1.0)
    helm_obj.data.materials.append(_make_armor_mat("StudioSteelPlateMat", (0.62, 0.66, 0.72, 1.0), roughness=0.24, metallic=0.88))

    # Sculpted sweeping plume (5 layered tapered curved ribbons emerging from top crest socket)
    bm_p = bmesh.new()
    for i, (ox, lift, tail_drop, spread_x) in enumerate((
        (0.000, 0.115, 0.020, 0.000),
        (-0.014, 0.098, 0.050, -0.026),
        (0.014, 0.098, 0.050, 0.026),
        (-0.022, 0.078, 0.088, -0.044),
        (0.022, 0.078, 0.088, 0.044),
    )):
        ctrl = [
            sock_p + Vector((ox * 0.4, -0.004, -0.004)),
            sock_p + Vector((ox * 0.8, 0.036, lift * 0.82)),
            sock_p + Vector((spread_x * 0.8, 0.115, lift)),
            sock_p + Vector((spread_x * 1.1, 0.205, lift * 0.35 - tail_drop * 0.3)),
            sock_p + Vector((spread_x * 1.2, 0.255, -tail_drop)),
        ]
        spine = _catmull_rom(ctrl, samples=16)
        n = len(spine)
        radii = [max(0.004, 0.024 * math.sin((k / (n - 1)) * math.pi * 0.88 + 0.18) * (1.0 - 0.65 * (k / (n - 1)))) for k in range(n)]
        _sweep_tapered_tube(bm_p, spine, radii, segs=8, cap_base=True, cap_tip=True)

    bm_p.normal_update()
    plume_mesh = bpy.data.meshes.new(f"{name_plume}Mesh")
    bm_p.to_mesh(plume_mesh)
    bm_p.free()
    for p in plume_mesh.polygons:
        p.use_smooth = True
    plume_obj = bpy.data.objects.new(name_plume, plume_mesh)
    bpy.context.scene.collection.objects.link(plume_obj)
    plume_obj.data.materials.append(_make_armor_mat("StudioPlumeMat", (0.92, 0.92, 0.95, 1.0), roughness=0.58, metallic=0.0))

    if arm_obj is not None and "Head" in arm_obj.data.bones:
        for obj in (helm_obj, plume_obj):
            obj.vertex_groups.clear()
            vg = obj.vertex_groups.new(name="Head")
            vg.add([v.index for v in obj.data.vertices], 1.0, "REPLACE")
            obj.parent = arm_obj
            amod = obj.modifiers.new("Armature", "ARMATURE")
            amod.object = arm_obj
    return helm_obj, plume_obj


def build_kite_shield_meshes(
    name_body: str = "LeftShield_KiteMesh",
    name_rim: str = "LeftShieldRim_TrimMesh",
) -> tuple[bpy.types.Mesh, bpy.types.Mesh]:
    """Curved medieval kite/heater shield aligned with WeaponSocket.L (+X out, +Y up, Z width)."""
    bm_body = bmesh.new()
    bm_rim = bmesh.new()

    offset = Vector((0.042, 0.065, 0.0))
    # Outline in (Y, Z) plane — arched broad top tapering to pointed lower tip
    profile = [
        (0.205, 0.000),
        (0.200, 0.088),
        (0.175, 0.160),
        (0.065, 0.162),
        (-0.065, 0.128),
        (-0.180, 0.068),
        (-0.270, 0.000),
        (-0.180, -0.068),
        (-0.065, -0.128),
        (0.065, -0.162),
        (0.175, -0.160),
        (0.200, -0.088),
    ]
    n = len(profile)

    def _curve_x(z_val: float) -> float:
        return -0.024 * ((z_val / 0.165) ** 2)

    front_ring = [bm_body.verts.new(offset + Vector((0.020 + _curve_x(pz), py, pz))) for py, pz in profile]
    back_ring = [bm_body.verts.new(offset + Vector((-0.006 + _curve_x(pz), py, pz))) for py, pz in profile]
    cf = bm_body.verts.new(offset + Vector((0.032, 0.010, 0.0)))
    cb = bm_body.verts.new(offset + Vector((-0.002, 0.010, 0.0)))
    for i in range(n):
        inext = (i + 1) % n
        bm_body.faces.new((cf, front_ring[i], front_ring[inext]))
        bm_body.faces.new((cb, back_ring[inext], back_ring[i]))
        bm_body.faces.new((front_ring[i], back_ring[i], back_ring[inext], front_ring[inext]))

    # Rear grip handle & forearm strap anchored cleanly to back of shield
    _add_beveled_box(bm_body, Vector((0.014, 0.0, 0.0)), (0.044, 0.032, 0.024), bevel=0.004)
    _add_beveled_box(bm_body, Vector((0.026, 0.095, 0.0)), (0.018, 0.028, 0.140), bevel=0.003)

    # Raised border rim loop along profile perimeter
    rim_pts = [offset + Vector((0.020 + _curve_x(pz), py, pz)) for py, pz in profile]
    rim_pts.append(rim_pts[0].copy())
    _sweep_tapered_tube(bm_rim, rim_pts, [0.013] * len(rim_pts), segs=6, cap_base=False, cap_tip=False)

    # Perimeter rivets
    for py, pz in profile:
        rp = offset + Vector((0.028 + _curve_x(pz), py * 0.90, pz * 0.90))
        bmesh.ops.create_uvsphere(bm_rim, u_segments=6, v_segments=5, radius=0.006, matrix=Matrix.Translation(rp))

    # Embossed central heraldic cross emblem
    _add_beveled_box(bm_rim, offset + Vector((0.030, 0.010, 0.0)), (0.012, 0.250, 0.024), bevel=0.002)
    _add_beveled_box(bm_rim, offset + Vector((0.030, 0.075, 0.0)), (0.012, 0.024, 0.160), bevel=0.002)

    bm_body.normal_update()
    mesh_body = bpy.data.meshes.new(name_body)
    bm_body.to_mesh(mesh_body)
    bm_body.free()
    for p in mesh_body.polygons:
        p.use_smooth = False

    bm_rim.normal_update()
    mesh_rim = bpy.data.meshes.new(name_rim)
    bm_rim.to_mesh(mesh_rim)
    bm_rim.free()
    for p in mesh_rim.polygons:
        p.use_smooth = True

    return mesh_body, mesh_rim
