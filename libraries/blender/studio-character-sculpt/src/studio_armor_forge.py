"""Reusable plate-armor, helm, scarf, broadsword, scabbard & shield builders (Character Pipeline v3).

Designed for armored tabletop miniature heroes (Warrior, Knight, Paladin, Dragoon, Dark Knight,
Cleric) using torso-restricted BVHTree projection, crisp SUBSURF + SOLIDIFY bevel silhouettes,
and Paintshop-compatible semantic mesh names:
  - Armor_Cuirass / Armor_Greaves / Armor_Vambraces / Spaulders_Armor / LeftShield_Round -> armor_pads
  - Headgear_Helm / Headgear_Horns -> headgear
  - Cloak_Scarf -> cloak_hood
  - LeftShieldRim_Trim -> laces_trim
"""

from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from studio_cloth_tailor import _build_region_bvh, _skull_metrics
from studio_garments import _add_beveled_box, transfer_body_weights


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


def build_plate_cuirass(
    body_obj: bpy.types.Object,
    tunic_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Armor_Cuirass",
) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Sculpted steel breastplate, backplate, 3-lame waist faulds & hip tassets (torso-locked weights)."""
    tm = _torso_metrics(arm_obj)
    src = tunic_obj if tunic_obj is not None else body_obj
    # Restrict BVHTree strictly to torso (never include wide sleeves!)
    torso_bvh = _build_region_bvh(src, z_min=tm["hips_z"] - 0.16, z_max=tm["neck_z"] + 0.04, abs_x_max=0.165)

    def _project(pt: Vector, clr: float, side_sign: float) -> Vector:
        """Project ray-directionally outward from torso centerline so steel hugs gambeson cleanly."""
        if torso_bvh is None:
            return pt
        center = Vector((0.0, 0.0, pt.z))
        out_dir = Vector((pt.x, pt.y, 0.0))
        if out_dir.length < 1e-4:
            out_dir = Vector((0.0, side_sign, 0.0))
        else:
            out_dir.normalize()
        # Query slightly outside expected chest/back surface
        probe = Vector((pt.x * 1.15, side_sign * 0.22 if abs(pt.y) > 0.02 else pt.y, pt.z))
        loc, nrm, _fi, _d = torso_bvh.find_nearest(probe)
        if loc is not None and nrm is not None:
            n_out = nrm.normalized()
            if n_out.dot(out_dir) < 0.0:
                n_out = -n_out
            # Clamp lateral extent strictly clear of arm sockets
            p_out = loc + n_out * clr
            return p_out
        return pt

    bm = bmesh.new()
    bm_trim = bmesh.new()

    z_bot = tm["hips_z"] + 0.045
    z_top = tm["neck_z"] - 0.032
    rows, cols = 12, 16

    # 1. Closed front + back cuirass shell with scalloped armholes and V-ridge sternum
    ring_verts: list[list[bmesh.types.BMVert]] = []
    for r in range(rows + 1):
        v = r / rows  # 0=waist, 1=collar
        z = z_bot + (z_top - z_bot) * v
        # Taper waist cleanly, broaden across chest
        chest_bulge = math.sin(min(1.0, v / 0.85) * math.pi) * 0.016
        rx = 0.132 + 0.022 * (v ** 0.8) + chest_bulge * 0.55
        # Scallop armhole clearance at upper sides (v > 0.55)
        arm_pinch = max(0.0, (v - 0.55) / 0.45)
        rx_eff = rx - arm_pinch * 0.036
        ry_front = 0.105 + chest_bulge + (0.014 if v > 0.45 else 0.0)
        ry_back = 0.098 + chest_bulge * 0.55
        row_v: list[bmesh.types.BMVert] = []
        for c in range(cols):
            ang = (c / cols) * math.tau  # 0 = +X, pi/2 = +Y (back), 3pi/2 = -Y (front)
            ca, sa = math.cos(ang), math.sin(ang)
            side_y = sa
            # Lower front/back dip subtly near neck for gorget scoop
            z_mod = z
            if v > 0.78:
                dip = ((v - 0.78) / 0.22) * 0.018
                z_mod -= dip * max(0.0, -sa) * 0.65
            # Scallop deep under the arms (sides |ca| > 0.75) so shoulders swing freely
            if v > 0.58 and abs(ca) > 0.72:
                sc = ((abs(ca) - 0.72) / 0.28) * ((v - 0.58) / 0.42)
                z_mod -= sc * 0.045

            ry = ry_back if sa >= 0.0 else ry_front
            # Slight forward pectoral & central sternum V-keel ridge
            keel = 0.0
            if sa < -0.25:
                center_prox = max(0.0, 1.0 - abs(ca) / 0.42)
                chest_env = math.sin(v * math.pi)
                keel = center_prox * chest_env * 0.016
            # Rolled gorget lip at top rim
            lip = 0.006 if r == rows else (0.003 if r == rows - 1 else 0.0)

            px = ca * (rx_eff + lip)
            py = sa * (ry + lip) - keel
            base_pt = Vector((px, py, z_mod))
            clr = 0.0095 + lip + (0.006 if sa < -0.25 else 0.0)
            p_proj = _project(base_pt, clr, 1.0 if side_y >= 0.0 else -1.0)
            # Enforce crisp sternum ridge & never drift wide into UpperArm sockets
            if sa < -0.25:
                p_proj.y -= keel * 0.65
            if v > 0.48:
                max_x = tm["shld_x"] - 0.022
                p_proj.x = max(-max_x, min(max_x, p_proj.x))
            row_v.append(bm.verts.new(p_proj))
        ring_verts.append(row_v)

    for r in range(rows):
        for c in range(cols):
            cn = (c + 1) % cols
            bm.faces.new((ring_verts[r][c], ring_verts[r][cn], ring_verts[r + 1][cn], ring_verts[r + 1][c]))

    # 2. Three overlapping waist fauld lames (z = hips_z + 0.055 down to hips_z - 0.045)
    for li in range(3):
        zt = tm["hips_z"] + 0.062 - li * 0.036
        zb = zt - 0.046
        rad_x = 0.138 + li * 0.010
        rad_y = 0.106 + li * 0.009
        l_top: list[bmesh.types.BMVert] = []
        l_bot: list[bmesh.types.BMVert] = []
        for c in range(cols):
            ang = (c / cols) * math.tau
            ca, sa = math.cos(ang), math.sin(ang)
            pt_t = _project(Vector((ca * rad_x, sa * rad_y, zt)), 0.011 + li * 0.0025, 1.0 if sa >= 0 else -1.0)
            pt_b = _project(Vector((ca * (rad_x + 0.008), sa * (rad_y + 0.008), zb)), 0.015 + li * 0.0035, 1.0 if sa >= 0 else -1.0)
            l_top.append(bm.verts.new(pt_t))
            l_bot.append(bm.verts.new(pt_b))
        for c in range(cols):
            cn = (c + 1) % cols
            bm.faces.new((l_bot[c], l_bot[cn], l_top[cn], l_top[c]))

    # 3. Left & Right sculpted hip tassets + front armored tabard flap
    tasset_z_top = tm["hips_z"] - 0.010
    tasset_z_bot = tm["hips_z"] - 0.165
    for sx in (-1.0, 1.0):
        t_rows, t_cols = 4, 4
        tgrid: list[list[bmesh.types.BMVert]] = []
        for r in range(t_rows + 1):
            tv = r / t_rows
            z = tasset_z_top + (tasset_z_bot - tasset_z_top) * tv
            row_v = []
            for c in range(t_cols + 1):
                tu = c / t_cols  # 0=front-side, 1=outer-hip
                ang = sx * (0.28 + tu * 0.72)
                x = sx * (0.095 + math.sin(abs(ang)) * 0.068 + tv * 0.022)
                y = -math.cos(ang) * (0.118 + tv * 0.020)
                pt = _project(Vector((x, y, z)), 0.018 + tv * 0.008, -1.0)
                pt.x = x
                pt.y = min(pt.y, y)
                row_v.append(bm.verts.new(pt))
            tgrid.append(row_v)
        for r in range(t_rows):
            for c in range(t_cols):
                if sx > 0:
                    bm.faces.new((tgrid[r][c], tgrid[r][c + 1], tgrid[r + 1][c + 1], tgrid[r + 1][c]))
                else:
                    bm.faces.new((tgrid[r][c], tgrid[r + 1][c], tgrid[r + 1][c + 1], tgrid[r][c + 1]))

    # Decorative front steel rivets along breastplate gorget & fauld rim
    for ix in range(-3, 4):
        rx = ix * 0.032
        loc_g = _project(Vector((rx, -0.11, z_top - 0.020)), 0.018, -1.0)
        bmesh.ops.create_uvsphere(bm_trim, u_segments=6, v_segments=5, radius=0.0045, matrix=Matrix.Translation(loc_g))
    for ix in range(-2, 3):
        rx = ix * 0.044
        loc_f = _project(Vector((rx, -0.12, tm["hips_z"] + 0.030)), 0.021, -1.0)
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

    trim_mesh = bpy.data.meshes.new(f"{name}RivetsMesh")
    bm_trim.to_mesh(trim_mesh)
    bm_trim.free()
    for p in trim_mesh.polygons:
        p.use_smooth = True
    trim_obj = bpy.data.objects.new(f"{name}Trim", trim_mesh)
    bpy.context.scene.collection.objects.link(trim_obj)
    trim_obj.data.materials.append(_make_armor_mat("StudioBrassTrimMat", (0.76, 0.62, 0.30, 1.0), roughness=0.30, metallic=0.90))

    transfer_body_weights(cuirass_obj, body_obj, arm_obj, max_influences=4)
    _restrict_weights_to_bones(cuirass_obj, ("Hips", "Spine", "Chest", "UpperChest"), "Chest")
    transfer_body_weights(trim_obj, body_obj, arm_obj, max_influences=4)
    _restrict_weights_to_bones(trim_obj, ("Hips", "Spine", "Chest", "UpperChest"), "Chest")
    return cuirass_obj, trim_obj


def build_draped_neck_scarf(
    body_obj: bpy.types.Object,
    cuirass_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Cloak_Scarf",
) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Thick folded 360-degree crimson neck scarf draping over cuirass gorget + twin cape clasps."""
    tm = _torso_metrics(arm_obj)
    body_bvh = _build_region_bvh(body_obj, z_min=tm["up_z"] - 0.04, z_max=tm["neck_z"] + 0.09, abs_x_max=0.19)
    cuir_bvh = _build_region_bvh(cuirass_obj, z_min=tm["up_z"] - 0.02, z_max=tm["neck_z"] + 0.02, abs_x_max=0.18) if cuirass_obj else None

    bm = bmesh.new()
    cols = 24
    rows = 8
    z_top = tm["neck_z"] + 0.015
    z_bot_base = tm["shld_z"] - 0.015

    grid: list[list[bmesh.types.BMVert]] = []
    for r in range(rows + 1):
        v = r / rows  # 0=neck collar top, 1=lower draped fold over upper chest
        row_v = []
        for c in range(cols):
            ang = (c / cols) * math.tau  # 3pi/2 = front (-Y), pi/2 = back (+Y)
            ca, sa = math.cos(ang), math.sin(ang)
            # Drape lower in the front V like the Warrior reference sprite
            front_drop = max(0.0, -sa) * 0.058
            back_drop = max(0.0, sa) * 0.008
            z = z_top - v * (z_top - z_bot_base + front_drop + back_drop)
            # Soft layered cloth bunching
            fold = math.sin(v * math.pi * 3.0 + ang * 2.0) * 0.0065
            rx = 0.068 + v * 0.092 + fold * 0.4
            ry = 0.068 + v * 0.072 + (0.018 * v if sa < 0 else 0.010 * v) + fold
            pt = Vector((ca * rx, sa * ry - 0.008, z))
            best_pt = pt
            for bvh in (cuir_bvh, body_bvh):
                if bvh is None:
                    continue
                loc, nrm, _fi, _d = bvh.find_nearest(pt)
                if loc is not None and nrm is not None:
                    out_d = Vector((ca, sa, 0.20 * (1.0 - v))).normalized()
                    n_out = nrm.normalized()
                    if n_out.dot(out_d) < 0.0:
                        n_out = -n_out
                    cand = loc + n_out * (0.011 + 0.006 * math.sin(v * math.pi) + max(0.0, fold))
                    # Push strictly outward from centerline
                    if Vector((cand.x, cand.y, 0.0)).length > Vector((best_pt.x, best_pt.y, 0.0)).length:
                        best_pt = cand
            row_v.append(bm.verts.new(best_pt))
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
    scarf_obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(scarf_obj)
    _apply_subsurf_solidify(scarf_obj, sub_levels=1, thickness=0.0065, offset=1.0)
    scarf_obj.data.materials.append(_make_armor_mat("StudioCrimsonClothMat", (0.58, 0.14, 0.16, 1.0), roughness=0.68, metallic=0.0))

    # Smooth UpperChest -> Neck weighting so head turns never tear the scarf
    scarf_obj.vertex_groups.clear()
    vg_uc = scarf_obj.vertex_groups.new(name="UpperChest")
    vg_nk = scarf_obj.vertex_groups.new(name="Neck")
    for vert in scarf_obj.data.vertices:
        wz = vert.co.z
        t_nk = max(0.0, min(1.0, (wz - (tm["neck_z"] - 0.06)) / 0.075))
        if t_nk > 0.01:
            vg_nk.add([vert.index], t_nk, "REPLACE")
        if 1.0 - t_nk > 0.01:
            vg_uc.add([vert.index], 1.0 - t_nk, "REPLACE")
    if arm_obj is not None:
        scarf_obj.parent = arm_obj
        amod = scarf_obj.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj

    # Twin circular beveled steel cape-clasp medallions on front-upper collarbones
    bm_c = bmesh.new()
    scarf_bvh = _build_region_bvh(scarf_obj, z_min=tm["shld_z"] - 0.05, z_max=tm["neck_z"] + 0.02, abs_x_max=0.18)
    for sx in (-1.0, 1.0):
        probe = Vector((sx * 0.088, -0.14, tm["shld_z"] + 0.012))
        if scarf_bvh is not None:
            loc, nrm, _fi, _d = scarf_bvh.find_nearest(probe)
            if loc is not None and nrm is not None:
                n_out = nrm.normalized()
                if n_out.y > 0.0:
                    n_out = -n_out
                pos = loc + n_out * 0.004
                rot = Vector((0.0, 0.0, 1.0)).rotation_difference(n_out).to_matrix().to_4x4()
            else:
                pos = probe
                rot = Matrix.Rotation(math.pi * 0.5, 4, "X")
        else:
            pos = probe
            rot = Matrix.Rotation(math.pi * 0.5, 4, "X")
        bmesh.ops.create_cone(
            bm_c, cap_ends=True, cap_tris=False, segments=14,
            radius1=0.019, radius2=0.015, depth=0.009,
            matrix=Matrix.Translation(pos) @ rot,
        )
        bmesh.ops.create_uvsphere(
            bm_c, u_segments=10, v_segments=6, radius=0.008,
            matrix=Matrix.Translation(pos + (rot.to_3x3() @ Vector((0.0, 0.0, 0.005)))),
        )
    clasp_mesh = bpy.data.meshes.new("CapeClaspsMesh")
    bm_c.to_mesh(clasp_mesh)
    bm_c.free()
    for p in clasp_mesh.polygons:
        p.use_smooth = True
    clasps_obj = bpy.data.objects.new("CapeClaspsTrim", clasp_mesh)
    bpy.context.scene.collection.objects.link(clasps_obj)
    clasps_obj.data.materials.append(_make_armor_mat("StudioSteelPlateMat", (0.58, 0.62, 0.68, 1.0), roughness=0.26, metallic=0.88))
    if arm_obj is not None:
        clasps_obj.parent = arm_obj
        vgc = clasps_obj.vertex_groups.new(name="UpperChest")
        vgc.add([v.index for v in clasps_obj.data.vertices], 1.0, "REPLACE")
        amod = clasps_obj.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj

    return scarf_obj, clasps_obj


def build_layered_plate_pauldrons(
    body_obj: bpy.types.Object,
    support_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Spaulders_Armor",
) -> bpy.types.Object:
    """Heavy 3-lame overlapping domed medieval steel shoulder pauldrons clearing Cape_Cloak."""
    tgt = support_obj if support_obj is not None else body_obj
    sup_bvh = _build_region_bvh(tgt, z_min=1.08, z_max=1.35, abs_x_max=0.30)
    bm = bmesh.new()

    for sx, bn in ((1.0, "UpperArm.L"), (-1.0, "UpperArm.R")):
        if arm_obj is not None and bn in arm_obj.data.bones:
            sh = arm_obj.matrix_world @ arm_obj.data.bones[bn].head_local
        else:
            sh = Vector((sx * 0.165, -0.02, 1.21))

        # 3 bold overlapping domed steel lames (top cap -> mid lame -> lower deltoid guard)
        for plate_idx, (z_off, span_y, span_x, dz_drop, clr) in enumerate((
            (0.052, 0.092, 0.078, 0.056, 0.014),
            (0.016, 0.088, 0.086, 0.058, 0.011),
            (-0.022, 0.076, 0.084, 0.052, 0.008),
        )):
            rows, cols = 6, 12
            pgrid: list[list[bmesh.types.BMVert]] = []
            for r in range(rows + 1):
                tv = r / rows  # 0=inner top, 1=outer flared edge
                row_v = []
                for c in range(cols + 1):
                    tu = (c / cols) * 2.0 - 1.0
                    ang = tu * math.radians(66.0)
                    y = sh.y + math.sin(ang) * span_y * (0.82 + 0.24 * tv)
                    x = sh.x + sx * (-0.010 + tv * span_x * math.cos(ang * 0.45))
                    # Raised lip ridge along outer bottom edge of each lame
                    lip = 0.006 if r == rows else 0.0
                    z = sh.z + z_off - (tv ** 1.25) * dz_drop - (tu * tu) * 0.014
                    pt = Vector((x + sx * lip, y, z))
                    if sup_bvh is not None:
                        loc, nrm, _fi, _d = sup_bvh.find_nearest(pt)
                        if loc is not None and nrm is not None:
                            n_out = nrm.normalized()
                            out_ref = Vector((sx * 0.72, math.sin(ang) * 0.30, 0.62)).normalized()
                            if n_out.dot(out_ref) < 0.0:
                                n_out = -n_out
                            cand = loc + n_out * (clr + lip)
                            # Keep outer domed volume proud of shoulder even where support ends
                            if abs(cand.x) > abs(pt.x) or cand.z > pt.z:
                                pt = cand
                    # Keep rear edge strictly lateral (|x| >= 0.115) so Cape_Cloak clears with 0 overlap
                    if y > sh.y + 0.03 and abs(pt.x) < 0.115:
                        pt.x = sx * 0.115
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
    """Open-faced Nordic spangenhelm (crest ridge, brow V-peak, cheekguards, nape guard) + curved horns."""
    sk = _skull_metrics(body_obj, arm_obj)
    hc: Vector = sk["center"]  # type: ignore[assignment]
    rx = max(0.078, float(sk["rx"]))
    ry = max(0.090, float(sk["ry"]))
    rz = max(0.098, float(sk["rz"]))
    eye_z = float(sk["eye_z"])
    chin_z = float(sk["chin_z"])

    # Tuck upper hair vertices strictly inside the helm dome so zero hair pokes through steel
    if hair_obj is not None and hair_obj.data is not None:
        inner_rx = rx + 0.002
        inner_ry = ry + 0.002
        inner_rz = rz * 0.88 + 0.002
        for v in hair_obj.data.vertices:
            if v.co.z > eye_z + 0.010:
                dx = (v.co.x - hc.x) / inner_rx
                dy = (v.co.y - hc.y) / inner_ry
                dz = (v.co.z - hc.z) / inner_rz
                d = math.sqrt(dx * dx + dy * dy + dz * dz)
                if d > 0.86:
                    s = 0.86 / d
                    v.co.x = hc.x + (v.co.x - hc.x) * s
                    v.co.y = hc.y + (v.co.y - hc.y) * s
                    v.co.z = hc.z + (v.co.z - hc.z) * s
        hair_obj.data.update()

    # Helm shell dimensions (+20 mm skull clearance)
    h_rx = rx + 0.021
    h_ry = ry + 0.022
    h_rz = rz * 0.96 + 0.020
    brow_z = eye_z + 0.044

    bm = bmesh.new()
    rows, cols = 10, 28
    rings: list[list[bmesh.types.BMVert]] = []
    for r in range(rows + 1):
        v = r / rows  # 0=rim/brow/nape, 1=crown peak
        lat = v * math.pi * 0.49
        ring: list[bmesh.types.BMVert] = []
        for c in range(cols):
            ang = (c / cols) * math.tau  # 0=+X, pi/2=+Y (back), 3pi/2=-Y (front)
            ca, sa = math.cos(ang), math.sin(ang)
            cl, sl = math.cos(lat), math.sin(lat)

            # Lower rim contour: open face with subtle V-brow over nose, angled cheekguards, flared nape guard
            base_z = brow_z
            flare = 0.0
            if sa < -0.25:
                # Front face opening: gentle central nasal V-peak leaving eyes 100% open & readable
                front_t = max(0.0, -sa - 0.25) / 0.75
                base_z = brow_z + 0.006 * (1.0 - front_t) - 0.008 * (front_t ** 2.0)
            elif abs(ca) > 0.65 and sa < 0.35:
                # Side cheekguards hugging jawline sides
                chk = ((abs(ca) - 0.65) / 0.35) * (1.0 - max(0.0, sa) / 0.35)
                base_z = brow_z - chk * (brow_z - chin_z - 0.012)
                flare = chk * 0.008
            elif sa >= 0.25:
                # Rear curved neck/nape guard (smooth curve, no duckbill flare)
                bk = (sa - 0.25) / 0.75
                base_z = brow_z - bk * 0.088
                flare = bk * 0.010

            z_dome = hc.z + sl * h_rz + (0.016 * (1.0 - v) if r == 0 else 0.0)
            z = base_z * ((1.0 - v) ** 1.35) + z_dome * (1.0 - (1.0 - v) ** 1.35)

            # Central fore-to-aft steel crest ridge
            crest = max(0.0, 1.0 - abs(ca) / 0.16) * (0.012 * math.sin(v * math.pi * 0.85))
            # Thickened brow band at r == 0..1
            band = 0.0065 if r <= 1 else 0.0

            x = hc.x + ca * cl * (h_rx + band + flare * (1.0 - v))
            y = hc.y + sa * cl * (h_ry + band + flare * (1.0 - v))
            z += crest
            ring.append(bm.verts.new(Vector((x, y, z))))
        rings.append(ring)

    for r in range(rows):
        for c in range(cols):
            cn = (c + 1) % cols
            bm.faces.new((rings[r][c], rings[r][cn], rings[r + 1][cn], rings[r + 1][c]))
    # Cap crown apex cleanly
    apex = bm.verts.new(Vector((hc.x, hc.y, hc.z + h_rz + 0.010)))
    for c in range(cols):
        cn = (c + 1) % cols
        bm.faces.new((rings[-1][c], rings[-1][cn], apex))

    # Horn mounting collar sockets on helm temples
    for sx in (-1.0, 1.0):
        sock_pos = Vector((hc.x + sx * (h_rx * 0.94), hc.y - 0.014, brow_z + 0.056))
        rot = Vector((0.0, 0.0, 1.0)).rotation_difference(Vector((sx * 0.95, -0.18, 0.24)).normalized()).to_matrix().to_4x4()
        bmesh.ops.create_cone(
            bm, cap_ends=True, cap_tris=False, segments=12,
            radius1=0.024, radius2=0.019, depth=0.020,
            matrix=Matrix.Translation(sock_pos) @ rot,
        )

    bm.normal_update()
    helm_mesh = bpy.data.meshes.new(f"{name_helm}Mesh")
    bm.to_mesh(helm_mesh)
    bm.free()
    for p in helm_mesh.polygons:
        p.use_smooth = True
    helm_obj = bpy.data.objects.new(name_helm, helm_mesh)
    bpy.context.scene.collection.objects.link(helm_obj)
    _apply_subsurf_solidify(helm_obj, sub_levels=1, thickness=0.0055, offset=1.0)
    helm_obj.data.materials.append(_make_armor_mat("StudioSteelPlateMat", (0.58, 0.62, 0.68, 1.0), roughness=0.26, metallic=0.88))

    # Pair of upward-and-forward-curving Nordic bone horns
    bm_h = bmesh.new()
    for sx in (-1.0, 1.0):
        ctrl = [
            Vector((hc.x + sx * (h_rx * 0.92), hc.y - 0.014, brow_z + 0.055)),
            Vector((hc.x + sx * (h_rx + 0.044), hc.y - 0.022, brow_z + 0.068)),
            Vector((hc.x + sx * (h_rx + 0.066), hc.y - 0.040, brow_z + 0.118)),
            Vector((hc.x + sx * (h_rx + 0.040), hc.y - 0.052, hc.z + h_rz + 0.068)),
        ]
        spine = _catmull_rom(ctrl, samples=16)
        radii = [0.020 * ((1.0 - (i / 15.0) * 0.88) ** 0.85) for i in range(16)]
        _sweep_tapered_tube(bm_h, spine, radii, segs=12, cap_base=True, cap_tip=True)

    bm_h.normal_update()
    horns_mesh = bpy.data.meshes.new(f"{name_horns}Mesh")
    bm_h.to_mesh(horns_mesh)
    bm_h.free()
    for p in horns_mesh.polygons:
        p.use_smooth = True
    horns_obj = bpy.data.objects.new(name_horns, horns_mesh)
    bpy.context.scene.collection.objects.link(horns_obj)
    horns_obj.data.materials.append(_make_armor_mat("StudioBoneHornMat", (0.78, 0.72, 0.58, 1.0), roughness=0.44, metallic=0.0))

    # Weight both 100% to Head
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
            t = 0.24 + (r / rows) * 0.66  # mid-forearm to wrist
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
) -> bpy.types.Object:
    """Conformal steel shin greaves + diamond-ridged poleyn kneecops."""
    bm = bmesh.new()
    src = boots_obj if boots_obj is not None else body_obj
    mw = src.matrix_world
    inv = mw.inverted()
    b_mw = body_obj.matrix_world
    b_inv = b_mw.inverted()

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
                tu = (c / cols) * 2.0 - 1.0  # -1..+1 around front (-Y)
                ang = tu * math.radians(102.0)
                dx, dy = math.sin(ang), -math.cos(ang)
                probe = Vector((cx + dx * 0.11, cy + dy * 0.11, z))
                tgt_o, t_mw, t_inv = (src, mw, inv) if z < 0.345 else (body_obj, b_mw, b_inv)
                hit, loc, nrm, _ = tgt_o.closest_point_on_mesh(t_inv @ probe)
                if hit and abs((t_mw @ loc).z - z) < 0.05:
                    wloc = t_mw @ loc
                    wnrm = (t_mw.to_3x3() @ nrm).normalized()
                    if wnrm.dot(Vector((dx, dy, 0.0))) < 0.0:
                        wnrm = -wnrm
                    keel = max(0.0, 1.0 - abs(tu) / 0.28) * 0.009
                    pt = wloc + wnrm * (0.0065 + lip + keel)
                else:
                    pt = Vector((cx + dx * (0.056 + lip), cy + dy * (0.056 + lip), z))
                row_v.append(bm.verts.new(pt))
            grid.append(row_v)
        for r in range(rows):
            for c in range(cols):
                bm.faces.new((grid[r][c], grid[r][c + 1], grid[r + 1][c + 1], grid[r + 1][c]))

        # 2. Diamond-ridged poleyn kneecop centered on LowerLeg head
        k_rows, k_cols = 5, 7
        kgrid: list[list[bmesh.types.BMVert]] = []
        for r in range(k_rows + 1):
            tv = (r / k_rows) * 2.0 - 1.0  # -1=bottom, +1=top
            row_v = []
            for c in range(k_cols + 1):
                tu = (c / k_cols) * 2.0 - 1.0  # -1=inner, +1=outer wing
                x = knee_p.x + sx * tu * (0.054 + (0.012 if tu > 0.3 else 0.0))
                z = knee_p.z + tv * 0.048
                dome = max(0.0, 1.0 - 0.55 * (tu * tu + tv * tv))
                ridge = max(0.0, 1.0 - abs(tu) / 0.30) * 0.010
                y = knee_p.y - 0.052 - dome * 0.018 - ridge
                row_v.append(bm.verts.new(Vector((x, y, z))))
            kgrid.append(row_v)
        for r in range(k_rows):
            for c in range(k_cols):
                if sx > 0:
                    bm.faces.new((kgrid[r][c], kgrid[r][c + 1], kgrid[r + 1][c + 1], kgrid[r + 1][c]))
                else:
                    bm.faces.new((kgrid[r][c], kgrid[r + 1][c], kgrid[r + 1][c + 1], kgrid[r][c + 1]))

    bm.normal_update()
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    _apply_subsurf_solidify(obj, sub_levels=1, thickness=0.0045, offset=1.0)
    obj.data.materials.append(_make_armor_mat("StudioSteelPlateMat", (0.58, 0.62, 0.68, 1.0), roughness=0.26, metallic=0.88))
    transfer_body_weights(obj, body_obj, arm_obj, max_influences=4)
    return obj


def build_broadsword_mesh(name: str = "RightBroadswordMesh") -> bpy.types.Mesh:
    """Fullered double-edged broadsword aligned with WeaponSocket +Y (~0.85 m total length)."""
    bm = bmesh.new()
    # Leather-wrapped grip centered at origin along Y
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=10,
        radius1=0.013, radius2=0.012, depth=0.130,
        matrix=Matrix.Rotation(math.pi * 0.5, 4, "X"),
    )
    # Faceted wheel pommel
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=12,
        radius1=0.025, radius2=0.025, depth=0.018,
        matrix=Matrix.Translation((0.0, -0.082, 0.0)) @ Matrix.Rotation(math.pi * 0.5, 4, "Y"),
    )
    # Wide beveled brass/steel crossguard
    _add_beveled_box(bm, Vector((0.0, 0.070, 0.0)), (0.026, 0.018, 0.175), bevel=0.004)
    # Tapered diamond cross-section broadsword blade (+0.075 .. +0.74 Y)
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
    # Scabbard body (+0.0 .. +0.52 Y)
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
    # Crossguard + sheathed grip + pommel protruding upward (-Y)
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
    # Shield face points along +X (outward from left forearm) so it guards left-front cleanly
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
    # Grip bar behind shield connecting back into WeaponSocket origin
    _add_beveled_box(bm_body, Vector((0.014, 0.0, 0.0)), (0.044, 0.032, 0.024), bevel=0.004)
    _add_beveled_box(bm_body, Vector((0.026, 0.095, 0.0)), (0.018, 0.028, 0.145), bevel=0.003)

    # Steel outer rim ring (torus-like extruded band)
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
    # 12 embossed rim rivets
    for i in range(12):
        ang = (i / 12.0) * math.tau
        rp = offset + Vector((0.028, math.cos(ang) * (radius - 0.004), math.sin(ang) * (radius - 0.004)))
        bmesh.ops.create_uvsphere(bm_rim, u_segments=6, v_segments=5, radius=0.0065, matrix=Matrix.Translation(rp))
    # Central domed steel boss (umbo) + 6 collar rivets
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
