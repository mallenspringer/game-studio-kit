"""Reusable spellcaster robes, hats, circlets, mantles, stoles, staves & props (Character Pipeline v3).

Designed for mage/healer tabletop miniature heroes (Sorcerer, Priest, Red/Blue/Time Mage,
Druid, Geomancer) using BVHTree ray-cast projection, leg-aware analytical skirt skinning,
and Paintshop-compatible semantic mesh names:
  - Tunic_Robe / Tunic_Mantle -> tunic_body
  - Cloak_Hood / Cloak_Stole -> cloak_hood
  - Headgear_Hat / Headgear_Circlet -> headgear
  - HatBand_Rim / RobeTrim_Hardware / MantleTrim_Hardware -> laces_trim
  - Wep_RightStaff -> weapons
  - Wep_StaffOrb_Glow / Wep_StaffJewel_Glow / Eyes_Glow -> eyes_glow
"""

from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from studio_cloth_tailor import _build_region_bvh, _forearm_cut_planes, _skull_metrics
from studio_garments import _add_beveled_box, extract_conformal_shell, transfer_body_weights


def _make_robe_mat(
    name: str,
    rgba: tuple[float, float, float, float],
    roughness: float = 0.62,
    metallic: float = 0.0,
    emission: tuple[float, float, float, float] | None = None,
    emission_strength: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = rgba
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = metallic
        if emission is not None and "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = emission
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def _apply_subsurf_solidify(obj: bpy.types.Object, sub_levels: int = 1, thickness: float = 0.0045, offset: float = 1.0) -> None:
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    if sub_levels > 0:
        sub = obj.modifiers.new("SubsurfRobe", "SUBSURF")
        sub.levels = sub_levels
        sub.render_levels = sub_levels
        bpy.ops.object.modifier_apply(modifier=sub.name)
    sol = obj.modifiers.new("SolidifyRobe", "SOLIDIFY")
    sol.thickness = thickness
    sol.offset = offset
    bpy.ops.object.modifier_apply(modifier=sol.name)


def _catmull_rom(pts: list[Vector], samples: int = 18) -> list[Vector]:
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
    segs: int = 10,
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


def _apply_leg_aware_skirt_weights(
    obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None,
    z_waist: float = 0.82,
    z_knee: float = 0.42,
    z_hem: float = 0.11,
) -> None:
    """Blend lower-skirt vertices smoothly into Hips/UpperLeg/LowerLeg so striding never clips the robe."""
    if arm_obj is None:
        return
    names = ("Hips", "UpperLeg.L", "UpperLeg.R", "LowerLeg.L", "LowerLeg.R")
    vgs = {bn: (obj.vertex_groups.get(bn) or obj.vertex_groups.new(name=bn)) for bn in names if bn in arm_obj.data.bones}
    if "Hips" not in vgs:
        return

    for v in obj.data.vertices:
        z = v.co.z
        if z >= z_waist:
            continue
        x = v.co.x
        t_down = max(0.0, min(1.0, (z_waist - z) / max(0.05, z_waist - z_hem)))
        # C1 smoothstep blend across x=0 so front/back skirt centerline never splits or pinches
        u = max(-1.0, min(1.0, x / 0.14))
        t_l = 0.5 + 0.5 * (u * (1.5 - 0.5 * u * u))
        t_r = 1.0 - t_l

        # Clear existing weights on lower skirt vertex before assigning clean leg blend
        for vg in obj.vertex_groups:
            vg.remove([v.index])

        w_hips = max(0.06, ((1.0 - t_down) ** 1.35) * 0.88 + 0.10 * (1.0 - abs(u)) * (1.0 - t_down * 0.65))
        w_leg_total = max(0.0, 1.0 - w_hips)
        t_lower = max(0.0, min(1.0, (z_knee + 0.08 - z) / max(0.05, z_knee + 0.08 - z_hem)))

        w_map: dict[str, float] = {"Hips": w_hips}
        if "UpperLeg.L" in vgs and t_l > 0.02:
            w_map["UpperLeg.L"] = w_leg_total * t_l * (1.0 - 0.72 * t_lower)
        if "LowerLeg.L" in vgs and t_l > 0.02 and t_lower > 0.01:
            w_map["LowerLeg.L"] = w_leg_total * t_l * (0.72 * t_lower)
        if "UpperLeg.R" in vgs and t_r > 0.02:
            w_map["UpperLeg.R"] = w_leg_total * t_r * (1.0 - 0.72 * t_lower)
        if "LowerLeg.R" in vgs and t_r > 0.02 and t_lower > 0.01:
            w_map["LowerLeg.R"] = w_leg_total * t_r * (0.72 * t_lower)

        # Keep at most 4 largest weights and normalize
        top4 = sorted(w_map.items(), key=lambda kv: kv[1], reverse=True)[:4]
        tot = sum(w for _, w in top4)
        if tot > 1e-5:
            for bn, w in top4:
                if w > 1e-4:
                    vgs[bn].add([v.index], w / tot, "REPLACE")
        else:
            vgs["Hips"].add([v.index], 1.0, "REPLACE")


def build_layered_mage_robe(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Tunic_Robe",
    open_front: bool = False,
    hem_z: float = 0.18,
    robe_color: tuple[float, float, float, float] = (0.18, 0.20, 0.42, 1.0),
    trim_color: tuple[float, float, float, float] = (0.80, 0.64, 0.28, 1.0),
    return_trim: bool = True,
) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Conformal mage bodice + wrist-length sleeves + pleated A-line bell skirt with leg-aware skinning."""
    cuts = _forearm_cut_planes(arm_obj, frac=0.72)

    def pred(p: Vector) -> bool:
        front_scoop = 0.026 * max(0.0, (-p.y - 0.01) / 0.09)
        if not (0.785 <= p.z <= 1.292 - front_scoop):
            return False
        for cp, cn, _ in cuts:
            if (p - cp).dot(cn) > 0.004 and abs(p.x) > 0.24:
                return False
        return abs(p.x) <= 0.56

    def sculpt(p: Vector, n: Vector) -> Vector:
        # Gently flare outer forearm sleeve cuff into classic mage bell sleeve
        flare = 0.0
        for cp, cn, is_l in cuts:
            if (p.x > 0.20 if is_l else p.x < -0.20):
                d = (p - cp).dot(cn)
                if -0.10 < d < 0.02:
                    flare = max(flare, ((d + 0.10) / 0.12) * 0.022)
        return p + n * flare

    bisects = [
        (Vector((0.0, 0.0, 0.790)), Vector((0.0, 0.0, 1.0)), False, True),
        (Vector((0.0, 0.0, 1.295)), Vector((0.0, 0.0, 1.0)), True, False),
    ]
    robe_obj = extract_conformal_shell(
        body_obj,
        name,
        pred,
        offset_m=0.010,
        thickness_m=0.0,
        sculpt_fn=sculpt,
        smooth_iters=3,
        material=_make_robe_mat(f"{name}Mat", robe_color, roughness=0.66),
        arm_obj=None,
        bisect_planes=bisects,
    )

    if cuts:
        bm_c = bmesh.new()
        bm_c.from_mesh(robe_obj.data)
        for cp, cn, is_left in cuts:
            arm_geom = [
                f for f in bm_c.faces
                if (f.calc_center_median().x > 0.20 if is_left else f.calc_center_median().x < -0.20)
            ]
            if arm_geom:
                vs = list({v for f in arm_geom for v in f.verts})
                es = list({e for f in arm_geom for e in f.edges})
                bmesh.ops.bisect_plane(
                    bm_c, geom=vs + es + arm_geom, dist=1e-4,
                    plane_co=cp, plane_no=cn, clear_outer=True, clear_inner=False,
                )
        bm_c.normal_update()
        bm_c.to_mesh(robe_obj.data)
        bm_c.free()

    bm = bmesh.new()
    bm.from_mesh(robe_obj.data)
    bm_trim = bmesh.new()

    waist_vs = [v.co for v in bm.verts if 0.79 <= v.co.z <= 0.85 and abs(v.co.x) <= 0.22]
    waist_cx = (sum(p.x for p in waist_vs) / len(waist_vs)) if waist_vs else 0.0
    waist_cy = (sum(p.y for p in waist_vs) / len(waist_vs)) if waist_vs else 0.0
    waist_rx = max((abs(p.x - waist_cx) for p in waist_vs), default=0.145)
    waist_ry = max((abs(p.y - waist_cy) for p in waist_vs), default=0.110)

    # Full-length pleated A-line bell skirt (z=0.835 .. hem_z)
    sk_cols, sk_rows = 36, 12
    sk_grid: list[list[bmesh.types.BMVert]] = []
    for r in range(sk_rows + 1):
        tv = r / sk_rows
        rx = waist_rx * (1.06 + tv * 1.24)
        ry = waist_ry * (1.06 + tv * 1.32)
        z = 0.835 - tv * (0.835 - hem_z)
        row_v = []
        for c in range(sk_cols):
            a = (c / sk_cols) * math.tau
            pleat = math.sin(a * 12.0) * (0.004 + 0.014 * tv)
            x = waist_cx + math.sin(a) * (rx + pleat)
            y = waist_cy - math.cos(a) * (ry + pleat)
            row_v.append(bm.verts.new(Vector((x, y, z))))
        sk_grid.append(row_v)

    for r in range(sk_rows):
        for c in range(sk_cols):
            cn_i = (c + 1) % sk_cols
            bm.faces.new((sk_grid[r][c], sk_grid[r + 1][c], sk_grid[r + 1][cn_i], sk_grid[r][cn_i]))

    # Optional front inverted-V over-robe border trim (Sorcerer look)
    if open_front:
        for sx in (-1.0, 1.0):
            pts_f: list[Vector] = []
            for r in range(sk_rows + 1):
                tv = r / sk_rows
                ang = sx * (0.10 + tv * 0.42)
                rx = waist_rx * (1.05 + tv * 1.02) + 0.012
                ry = waist_ry * (1.05 + tv * 1.05) + 0.012
                z = 0.835 - tv * (0.835 - hem_z)
                pts_f.append(Vector((waist_cx + math.sin(ang) * rx, waist_cy - math.cos(ang) * ry, z)))
            _sweep_tapered_tube(bm_trim, pts_f, [0.009] * len(pts_f), segs=6)

    # Gold hem border band at bottom of bell skirt
    hem_pts = [v.co.copy() for v in sk_grid[-1]] + [sk_grid[-1][0].co.copy()]
    _sweep_tapered_tube(bm_trim, hem_pts, [0.011] * len(hem_pts), segs=6, cap_base=False, cap_tip=False)

    # Fitted sleeve cuff trim rings extracted strictly from boundary sleeve border vertices
    cuff_ranges: list[tuple[int, int, str]] = []
    for cp, cn, is_left in cuts:
        ref = Vector((0.0, 0.0, 1.0)) if abs(cn.z) < 0.85 else Vector((1.0, 0.0, 0.0))
        u_ax = ref.cross(cn).normalized()
        v_ax = cn.cross(u_ax).normalized()
        ring_vs = [
            v.co.copy() for v in bm.verts
            if v.is_boundary
            and (v.co.x > 0.20 if is_left else v.co.x < -0.20)
            and abs((v.co - cp).dot(cn)) <= 0.025
        ]
        if len(ring_vs) < 8:
            ring_vs = [
                v.co.copy() for v in bm.verts
                if (v.co.x > 0.20 if is_left else v.co.x < -0.20)
                and abs((v.co - cp).dot(cn)) <= 0.010
            ]
        if len(ring_vs) >= 8:
            c0 = sum(ring_vs, Vector((0.0, 0.0, 0.0))) / len(ring_vs)
            sorted_vs = sorted(
                ring_vs,
                key=lambda pt: math.atan2((pt - c0).dot(v_ax), (pt - c0).dot(u_ax)),
            )
            c_pts = [pt + (pt - c0).normalized() * 0.002 for pt in sorted_vs]
            c_pts.append(c_pts[0].copy())
            v_start = len(bm_trim.verts)
            _sweep_tapered_tube(bm_trim, c_pts, [0.0065] * len(c_pts), segs=6, cap_base=False, cap_tip=False)
            v_end = len(bm_trim.verts)
            cuff_ranges.append((v_start, v_end, "LowerArm.L" if is_left else "LowerArm.R"))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()
    bm.to_mesh(robe_obj.data)
    bm.free()
    for p in robe_obj.data.polygons:
        p.use_smooth = True

    sol = robe_obj.modifiers.new("SolidifyRobe", "SOLIDIFY")
    sol.thickness = 0.0042
    sol.offset = 1.0
    bpy.ops.object.select_all(action="DESELECT")
    robe_obj.select_set(True)
    bpy.context.view_layer.objects.active = robe_obj
    bpy.ops.object.modifier_apply(modifier=sol.name)

    trim_mesh = bpy.data.meshes.new("RobeTrim_HardwareMesh")
    bm_trim.to_mesh(trim_mesh)
    bm_trim.free()
    for p in trim_mesh.polygons:
        p.use_smooth = True
    trim_obj = bpy.data.objects.new("RobeTrim_Hardware", trim_mesh)
    bpy.context.scene.collection.objects.link(trim_obj)
    trim_obj.data.materials.append(_make_robe_mat("StudioRobeTrimMat", trim_color, roughness=0.34, metallic=0.78))

    transfer_body_weights(robe_obj, body_obj, arm_obj, max_influences=4)
    _apply_leg_aware_skirt_weights(robe_obj, arm_obj, z_waist=0.82, z_knee=0.42, z_hem=hem_z)

    transfer_body_weights(trim_obj, body_obj, arm_obj, max_influences=4)
    _apply_leg_aware_skirt_weights(trim_obj, arm_obj, z_waist=0.82, z_knee=0.42, z_hem=hem_z)
    # Pin sleeve cuff trim rings strictly by exact vertex index range to LowerArm.L/R
    if arm_obj is not None and cuff_ranges:
        for v_start, v_end, bone_name in cuff_ranges:
            if bone_name not in arm_obj.data.bones:
                continue
            target_vg = trim_obj.vertex_groups.get(bone_name) or trim_obj.vertex_groups.new(name=bone_name)
            for idx in range(v_start, min(v_end, len(trim_obj.data.vertices))):
                for vg in trim_obj.vertex_groups:
                    vg.remove([idx])
                target_vg.add([idx], 1.0, "REPLACE")
    return robe_obj, trim_obj


def build_pointed_wizard_hat(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    name_hat: str = "Headgear_Hat",
    name_band: str = "HatBand_Rim",
) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Wide-brimmed crooked pointed wizard hat ray-cast strictly outside cranial BVHTree + hatband."""
    sk = _skull_metrics(body_obj, arm_obj)
    hc: Vector = sk["center"]  # type: ignore[assignment]
    rx = max(0.080, float(sk["rx"]))
    ry = max(0.092, float(sk["ry"]))
    rz = max(0.100, float(sk["rz"]))
    neck_z = float(sk["neck_z"])
    eye_z = float(sk["eye_z"])
    skull_bvh = _build_region_bvh(body_obj, z_min=neck_z + 0.02, z_max=hc.z + rz + 0.06, abs_x_max=0.12)

    brim_z = eye_z + 0.036
    base_rx = rx + 0.028
    base_ry = ry + 0.030

    bm = bmesh.new()
    segs = 32
    # 1. Wide undulating scalloped brim (inner edge tucked cleanly around head, outer radius ~0.27 m)
    brim_rings: list[list[bmesh.types.BMVert]] = []
    for r in range(5):
        tv = r / 4.0
        ring = []
        for c in range(segs):
            ang = (c / segs) * math.tau
            ca, sa = math.cos(ang), math.sin(ang)
            rad_x = base_rx + tv * (0.265 - base_rx)
            rad_y = base_ry + tv * (0.275 - base_ry)
            # Subtle organic wave & gentle lift at front brow & rear shoulders
            wave = math.sin(ang * 3.0 + 0.5) * 0.014 * tv
            arch = (-sa * 0.012 + max(0.0, sa) * 0.018) * tv
            z = brim_z - (tv ** 1.4) * 0.036 + wave + arch
            pt = Vector((hc.x + ca * rad_x, hc.y + sa * rad_y, z))
            if skull_bvh is not None and r == 0:
                d_out = Vector((ca, sa, 0.0)).normalized()
                hl, _, _, _ = skull_bvh.ray_cast(Vector((hc.x, hc.y, z)) + d_out * 0.25, -d_out, 0.25)
                if hl is not None:
                    min_r = Vector((hl.x - hc.x, hl.y - hc.y, 0.0)).length + 0.022
                    if Vector((pt.x - hc.x, pt.y - hc.y, 0.0)).length < min_r:
                        pt.x = hc.x + ca * min_r
                        pt.y = hc.y + sa * min_r
            ring.append(bm.verts.new(pt))
        brim_rings.append(ring)
    for r in range(4):
        for c in range(segs):
            cn = (c + 1) % segs
            bm.faces.new((brim_rings[r][c], brim_rings[r][cn], brim_rings[r + 1][cn], brim_rings[r + 1][c]))

    # 2. Tall crooked pointed cone bending back-left along Catmull-Rom spine
    ctrl = [
        Vector((hc.x, hc.y, brim_z + 0.002)),
        Vector((hc.x + 0.006, hc.y + 0.022, brim_z + 0.145)),
        Vector((hc.x + 0.038, hc.y + 0.088, brim_z + 0.265)),
        Vector((hc.x + 0.068, hc.y + 0.155, brim_z + 0.315)),
        Vector((hc.x + 0.082, hc.y + 0.185, brim_z + 0.295)),
    ]
    spine = _catmull_rom(ctrl, samples=14)
    cone_rings: list[list[bmesh.types.BMVert]] = []
    for i, sp in enumerate(spine):
        tv = i / (len(spine) - 1)
        scale_r = (1.0 - tv) ** 1.05
        crx = max(0.003, base_rx * scale_r)
        cry = max(0.003, base_ry * scale_r)
        ring = []
        for c in range(segs):
            ang = (c / segs) * math.tau
            fold = math.sin(ang * 5.0 + tv * 4.0) * 0.006 * (1.0 - tv)
            ring.append(bm.verts.new(sp + Vector((math.cos(ang) * (crx + fold), math.sin(ang) * (cry + fold), 0.0))))
        cone_rings.append(ring)
    for i in range(len(cone_rings) - 1):
        for c in range(segs):
            cn = (c + 1) % segs
            bm.faces.new((cone_rings[i][c], cone_rings[i][cn], cone_rings[i + 1][cn], cone_rings[i + 1][c]))
    bm.faces.new(cone_rings[-1])

    bm.normal_update()
    hat_mesh = bpy.data.meshes.new(f"{name_hat}Mesh")
    bm.to_mesh(hat_mesh)
    bm.free()
    for p in hat_mesh.polygons:
        p.use_smooth = True
    hat_obj = bpy.data.objects.new(name_hat, hat_mesh)
    bpy.context.scene.collection.objects.link(hat_obj)
    _apply_subsurf_solidify(hat_obj, sub_levels=1, thickness=0.0055, offset=1.0)
    hat_obj.data.materials.append(_make_robe_mat("StudioWizardHatMat", (0.20, 0.16, 0.42, 1.0), roughness=0.68))

    # 3. Hatband wrapping base of cone + small front buckle
    bm_b = bmesh.new()
    b_rings = []
    for z_off, rad_pad in ((0.006, 0.011), (0.046, 0.005)):
        ring = []
        for c in range(segs):
            ang = (c / segs) * math.tau
            ring.append(bm_b.verts.new(Vector((
                hc.x + math.cos(ang) * (base_rx + rad_pad),
                hc.y + math.sin(ang) * (base_ry + rad_pad),
                brim_z + z_off,
            ))))
        b_rings.append(ring)
    for c in range(segs):
        cn = (c + 1) % segs
        bm_b.faces.new((b_rings[0][c], b_rings[0][cn], b_rings[1][cn], b_rings[1][c]))
    _add_beveled_box(bm_b, Vector((hc.x, hc.y - base_ry - 0.012, brim_z + 0.026)), (0.036, 0.014, 0.034), bevel=0.003)

    bm_b.normal_update()
    band_mesh = bpy.data.meshes.new(f"{name_band}Mesh")
    bm_b.to_mesh(band_mesh)
    bm_b.free()
    for p in band_mesh.polygons:
        p.use_smooth = True
    band_obj = bpy.data.objects.new(name_band, band_mesh)
    bpy.context.scene.collection.objects.link(band_obj)
    _apply_subsurf_solidify(band_obj, sub_levels=0, thickness=0.0035, offset=1.0)
    band_obj.data.materials.append(_make_robe_mat("StudioHatBandMat", (0.48, 0.28, 0.62, 1.0), roughness=0.45, metallic=0.25))

    if arm_obj is not None and "Head" in arm_obj.data.bones:
        for obj in (hat_obj, band_obj):
            obj.vertex_groups.clear()
            vg = obj.vertex_groups.new(name="Head")
            vg.add([v.index for v in obj.data.vertices], 1.0, "REPLACE")
            obj.parent = arm_obj
            amod = obj.modifiers.new("Armature", "ARMATURE")
            amod.object = arm_obj
    return hat_obj, band_obj


def build_sorcerer_shadow_cowl(
    body_obj: bpy.types.Object,
    robe_obj: bpy.types.Object | None,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Cloak_Hood",
) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Deep draped neck cowl/mantle + round golden throat clasp medallion."""
    neck_z = float((arm_obj.matrix_world @ arm_obj.data.bones["Neck"].head_local).z) if (arm_obj and "Neck" in arm_obj.data.bones) else 1.29
    shld_z = float((arm_obj.matrix_world @ arm_obj.data.bones["UpperArm.L"].head_local).z) if (arm_obj and "UpperArm.L" in arm_obj.data.bones) else 1.21
    src = robe_obj if robe_obj is not None else body_obj
    sup_bvh = _build_region_bvh(src, z_min=shld_z - 0.16, z_max=neck_z + 0.08, abs_x_max=0.24)
    body_bvh = _build_region_bvh(body_obj, z_min=shld_z - 0.10, z_max=neck_z + 0.10, abs_x_max=0.18)

    bm = bmesh.new()
    cols, rows = 28, 9
    grid: list[list[bmesh.types.BMVert]] = []
    for r in range(rows + 1):
        v = r / rows
        row_v = []
        for c in range(cols):
            ang = (c / cols) * math.tau
            ca, sa = math.cos(ang), math.sin(ang)
            drop = 0.085 + max(0.0, sa) * 0.055 + max(0.0, -sa) * 0.032
            z = (neck_z + 0.045) - v * (0.045 + (neck_z - shld_z) + drop)
            fold = math.sin(ang * 6.0 + v * 2.0) * 0.006 * v
            rx = 0.072 + v * 0.145 + fold
            ry = 0.074 + v * 0.095 + fold
            pt = Vector((ca * rx, sa * ry - 0.008, z))
            best_pt = pt
            for bvh in (sup_bvh, body_bvh):
                if bvh is None:
                    continue
                loc, nrm, _fi, _d = bvh.find_nearest(pt)
                if loc is not None and nrm is not None:
                    out_d = Vector((ca, sa, 0.25 * (1.0 - v))).normalized()
                    n_out = nrm.normalized()
                    if n_out.dot(out_d) < 0.0:
                        n_out = -n_out
                    cand = loc + n_out * (0.013 + 0.005 * v)
                    if Vector((cand.x, cand.y, 0.0)).length > Vector((best_pt.x, best_pt.y, 0.0)).length:
                        best_pt = cand
            row_v.append(bm.verts.new(best_pt))
        grid.append(row_v)
    for r in range(rows):
        for c in range(cols):
            cn = (c + 1) % cols
            bm.faces.new((grid[r][c], grid[r][cn], grid[r + 1][cn], grid[r + 1][c]))

    # Fitted rear/side shadow head shroud wrapping back/sides of cranium, ears & nape
    # (open strictly across the front face aperture under the hat brim)
    sk = _skull_metrics(body_obj, arm_obj)
    hc: Vector = sk["center"]  # type: ignore[assignment]
    eye_z = float(sk["eye_z"])
    skull_bvh = _build_region_bvh(body_obj, z_min=neck_z - 0.02, z_max=eye_z + 0.08, abs_x_max=0.14)
    sh_cols, sh_rows = 20, 7
    sh_grid: list[list[bmesh.types.BMVert]] = []
    # Sweep angle from right temple (-20 deg) around back (+90 deg) to left temple (+200 deg)
    ang_start = math.radians(-20.0)
    ang_end = math.radians(200.0)
    for r in range(sh_rows + 1):
        tv = r / sh_rows
        z = (eye_z + 0.056) - tv * ((eye_z + 0.056) - (neck_z - 0.01))
        row_v = []
        for c in range(sh_cols + 1):
            tu = c / sh_cols
            ang = ang_start + tu * (ang_end - ang_start)
            ca, sa = math.cos(ang), math.sin(ang)
            pt = Vector((hc.x + ca * 0.092, hc.y + sa * 0.102, z))
            if skull_bvh is not None:
                d_out = Vector((ca, sa, 0.0)).normalized()
                hl, _, _, _ = skull_bvh.ray_cast(Vector((hc.x, hc.y, z)) + d_out * 0.24, -d_out, 0.24)
                if hl is not None:
                    r_sk = Vector((hl.x - hc.x, hl.y - hc.y, 0.0)).length + 0.008
                    pt.x = hc.x + ca * r_sk
                    pt.y = hc.y + sa * r_sk
            if pt.y < hc.y - 0.035:
                pt.y = hc.y - 0.035
            row_v.append(bm.verts.new(pt))
        sh_grid.append(row_v)
    for r in range(sh_rows):
        for c in range(sh_cols):
            bm.faces.new((sh_grid[r][c], sh_grid[r][c + 1], sh_grid[r + 1][c + 1], sh_grid[r + 1][c]))

    bm.normal_update()
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    cowl_obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(cowl_obj)
    _apply_subsurf_solidify(cowl_obj, sub_levels=1, thickness=0.0055, offset=1.0)
    cowl_obj.data.materials.append(_make_robe_mat("StudioSorcererCowlMat", (0.14, 0.12, 0.30, 1.0), roughness=0.68))

    cowl_obj.vertex_groups.clear()
    vg_uc = cowl_obj.vertex_groups.new(name="UpperChest")
    vg_nk = cowl_obj.vertex_groups.new(name="Neck")
    vg_hd = cowl_obj.vertex_groups.new(name="Head") if (arm_obj and "Head" in arm_obj.data.bones) else None
    for vert in cowl_obj.data.vertices:
        z = vert.co.z
        if vg_hd is not None and z >= neck_z + 0.035:
            vg_hd.add([vert.index], 1.0, "REPLACE")
        elif z > neck_z - 0.02:
            t_hd = max(0.0, min(1.0, (z - (neck_z - 0.02)) / 0.055))
            if t_hd > 0.01:
                (vg_hd or vg_nk).add([vert.index], t_hd, "REPLACE")
            if 1.0 - t_hd > 0.01:
                vg_nk.add([vert.index], 1.0 - t_hd, "REPLACE")
        else:
            vg_uc.add([vert.index], 1.0, "REPLACE")
    if arm_obj is not None:
        cowl_obj.parent = arm_obj
        amod = cowl_obj.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj

    # Round golden throat clasp brooch
    bm_c = bmesh.new()
    b_pos = Vector((0.0, -0.118, shld_z + 0.018))
    if sup_bvh is not None:
        loc, nrm, _, _ = sup_bvh.find_nearest(b_pos)
        if loc is not None and nrm is not None:
            n_out = nrm.normalized()
            if n_out.y > 0.0:
                n_out = -n_out
            b_pos = loc + n_out * 0.016
    bmesh.ops.create_cone(
        bm_c, cap_ends=True, cap_tris=False, segments=16,
        radius1=0.026, radius2=0.020, depth=0.012,
        matrix=Matrix.Translation(b_pos) @ Matrix.Rotation(math.pi * 0.5, 4, "X"),
    )
    clasp_mesh = bpy.data.meshes.new("ThroatClaspMesh")
    bm_c.to_mesh(clasp_mesh)
    bm_c.free()
    for p in clasp_mesh.polygons:
        p.use_smooth = True
    clasp_obj = bpy.data.objects.new("ThroatClaspTrim", clasp_mesh)
    bpy.context.scene.collection.objects.link(clasp_obj)
    clasp_obj.data.materials.append(_make_robe_mat("StudioRobeTrimMat", (0.82, 0.66, 0.28, 1.0), roughness=0.30, metallic=0.88))
    if arm_obj is not None:
        clasp_obj.parent = arm_obj
        vgc = clasp_obj.vertex_groups.new(name="UpperChest")
        vgc.add([v.index for v in clasp_obj.data.vertices], 1.0, "REPLACE")
        amod = clasp_obj.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj
    return cowl_obj, clasp_obj


def build_glowing_shadow_eyes(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    name: str = "Eyes_Glow",
) -> bpy.types.Object:
    """Pair of luminous golden almond eye lenses placed cleanly in front of MPFB2 eye sockets."""
    el = body_obj.get("eye_left_pos")
    er = body_obj.get("eye_right_pos")
    sk = _skull_metrics(body_obj, arm_obj)
    hc: Vector = sk["center"]  # type: ignore[assignment]
    eye_z = float(sk["eye_z"])
    p_l = Vector(el) if el is not None else Vector((0.029, hc.y - 0.088, eye_z))
    p_r = Vector(er) if er is not None else Vector((-0.029, hc.y - 0.088, eye_z))

    bm = bmesh.new()
    for sx, ep in ((1.0, p_l), (-1.0, p_r)):
        pos = Vector((ep.x, ep.y - 0.008, ep.z))
        xf = (
            Matrix.Translation(pos)
            @ Matrix.Rotation(math.radians(sx * -12.0), 4, "Y")
            @ Matrix.Diagonal((0.017, 0.008, 0.011, 1.0))
        )
        bmesh.ops.create_uvsphere(bm, u_segments=12, v_segments=8, radius=1.0, matrix=xf)
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.data.materials.append(_make_robe_mat(
        "StudioShadowEyesGlowMat",
        (1.0, 0.80, 0.22, 1.0),
        roughness=0.10,
        metallic=0.0,
        emission=(1.0, 0.72, 0.16, 1.0),
        emission_strength=4.5,
    ))
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        obj.parent = arm_obj
        vg = obj.vertex_groups.new(name="Head")
        vg.add([v.index for v in obj.data.vertices], 1.0, "REPLACE")
        amod = obj.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj
    return obj


def build_sacred_circlet(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    hair_obj: bpy.types.Object | None = None,
    name: str = "Headgear_Circlet",
) -> bpy.types.Object:
    """Golden brow diadem ray-cast outside hair & skull with central diamond gem bezel."""
    sk = _skull_metrics(body_obj, arm_obj)
    hc: Vector = sk["center"]  # type: ignore[assignment]
    eye_z = float(sk["eye_z"])
    cz = eye_z + 0.052
    h_bvh = _build_region_bvh(hair_obj, z_min=eye_z, z_max=cz + 0.08, abs_x_max=0.15) if hair_obj else None
    b_bvh = _build_region_bvh(body_obj, z_min=eye_z + 0.01, z_max=cz + 0.06, abs_x_max=0.12)

    bm = bmesh.new()
    segs = 32
    pts = []
    for c in range(segs + 1):
        ang = (c / segs) * math.tau
        ca, sa = math.cos(ang), math.sin(ang)
        d = Vector((ca, sa, 0.0)).normalized()
        max_r = 0.088
        for bvh in (h_bvh, b_bvh):
            if bvh is None:
                continue
            hl, _, _, _ = bvh.ray_cast(Vector((hc.x, hc.y, cz)) + d * 0.22, -d, 0.22)
            if hl is not None:
                r = Vector((hl.x - hc.x, hl.y - hc.y, 0.0)).length
                if r > max_r:
                    max_r = r
        dip = -0.012 if sa < -0.5 else 0.0
        pts.append(Vector((hc.x + ca * (max_r + 0.008), hc.y + sa * (max_r + 0.008), cz + dip * ((-sa - 0.5) / 0.5))))
    _sweep_tapered_tube(bm, pts, [0.0085] * len(pts), segs=8, cap_base=False, cap_tip=False)

    # Central forehead diamond bezel
    front_p = min(pts, key=lambda p: p.y)
    _add_beveled_box(bm, front_p + Vector((0.0, -0.007, 0.002)), (0.026, 0.012, 0.026), rot=Matrix.Rotation(math.pi * 0.25, 4, "Y"), bevel=0.003)

    bm.normal_update()
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.data.materials.append(_make_robe_mat("StudioCircletGoldMat", (0.86, 0.68, 0.26, 1.0), roughness=0.22, metallic=0.92))
    if arm_obj is not None and "Head" in arm_obj.data.bones:
        obj.parent = arm_obj
        vg = obj.vertex_groups.new(name="Head")
        vg.add([v.index for v in obj.data.vertices], 1.0, "REPLACE")
        amod = obj.modifiers.new("Armature", "ARMATURE")
        amod.object = arm_obj
    return obj


def build_priest_mantle_and_stole(
    body_obj: bpy.types.Object,
    robe_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
) -> tuple[bpy.types.Object, bpy.types.Object, bpy.types.Object]:
    """Ivory domed shoulder capelet (`Tunic_Mantle`), crimson tabard/stole (`Cloak_Stole`), and gold trim/cross (`MantleTrim_Hardware`)."""
    neck_z = float((arm_obj.matrix_world @ arm_obj.data.bones["Neck"].head_local).z) if (arm_obj and "Neck" in arm_obj.data.bones) else 1.29
    shld_z = float((arm_obj.matrix_world @ arm_obj.data.bones["UpperArm.L"].head_local).z) if (arm_obj and "UpperArm.L" in arm_obj.data.bones) else 1.20
    robe_bvh = _build_region_bvh(robe_obj, z_min=0.14, z_max=neck_z + 0.04, abs_x_max=0.40)
    mantle_bvh = _build_region_bvh(robe_obj, z_min=shld_z - 0.14, z_max=neck_z + 0.04, abs_x_max=0.19)

    # 1. Ivory shoulder capelet (Tunic_Mantle) — torso-only short capelet with U-shaped shoulder armhole arches
    bm_m = bmesh.new()
    bm_t = bmesh.new()
    cols, rows = 28, 7
    mgrid: list[list[bmesh.types.BMVert]] = []
    for r in range(rows + 1):
        v = r / rows
        row_v = []
        for c in range(cols):
            ang = (c / cols) * math.tau
            ca, sa = math.cos(ang), math.sin(ang)
            arm_arch = abs(ca) ** 2.4
            z_top = (neck_z - 0.008) - 0.024 * max(0.0, -sa)
            z_bot = (shld_z - 0.120 - 0.015 * max(0.0, sa)) * (1.0 - arm_arch) + (shld_z + 0.018) * arm_arch
            z = z_top - v * max(0.020, z_top - z_bot)
            rx = 0.072 + v * (0.065 + 0.070 * (1.0 - arm_arch))
            ry = 0.072 + v * 0.108
            pt = Vector((ca * rx, sa * ry - 0.006, z))
            if mantle_bvh is not None:
                origin = Vector((0.0, 0.0, z)) + Vector((ca, sa, 0.0)) * 0.45
                direction = Vector((-ca, -sa, 0.0))
                hl, _hn, _, _ = mantle_bvh.ray_cast(origin, direction, 0.45)
                if hl is not None:
                    out_dir = Vector((ca, sa, 0.15 * (1.0 - v))).normalized()
                    cand = hl + out_dir * (0.016 + 0.006 * v)
                    if Vector((cand.x, cand.y, 0.0)).length > Vector((pt.x, pt.y, 0.0)).length:
                        pt = cand
                else:
                    loc, nrm, _, _ = mantle_bvh.find_nearest(pt)
                    if loc is not None and nrm is not None:
                        out_d = Vector((ca, sa, 0.3 * (1.0 - v))).normalized()
                        n_out = nrm.normalized()
                        if n_out.dot(out_d) < 0.0:
                            n_out = -n_out
                        cand = loc + n_out * (0.016 + 0.006 * v)
                        if Vector((cand.x, cand.y, 0.0)).length > Vector((pt.x, pt.y, 0.0)).length:
                            pt = cand
            row_v.append(bm_m.verts.new(pt))
        mgrid.append(row_v)
    for r in range(rows):
        for c in range(cols):
            cn = (c + 1) % cols
            bm_m.faces.new((mgrid[r][c], mgrid[r][cn], mgrid[r + 1][cn], mgrid[r + 1][c]))

    # Gold border rim around mantle hem
    m_hem = [v.co.copy() for v in mgrid[-1]] + [mgrid[-1][0].co.copy()]
    _sweep_tapered_tube(bm_t, m_hem, [0.0075] * len(m_hem), segs=6, cap_base=False, cap_tip=False)

    bm_m.normal_update()
    m_mesh = bpy.data.meshes.new("Tunic_MantleMesh")
    bm_m.to_mesh(m_mesh)
    bm_m.free()
    for p in m_mesh.polygons:
        p.use_smooth = True
    mantle_obj = bpy.data.objects.new("Tunic_Mantle", m_mesh)
    bpy.context.scene.collection.objects.link(mantle_obj)
    _apply_subsurf_solidify(mantle_obj, sub_levels=1, thickness=0.0045, offset=1.0)
    mantle_obj.data.materials.append(_make_robe_mat("StudioPriestIvoryMat", (0.90, 0.88, 0.82, 1.0), roughness=0.62))

    # Golden chest cross pendant placed strictly proud of mantle_obj front surface
    cross_z = shld_z - 0.052
    front_candidates = [
        v.co.y for v in mantle_obj.data.vertices
        if abs(v.co.x) <= 0.025 and abs(v.co.z - cross_z) <= 0.025
    ]
    front_y = min(front_candidates) if front_candidates else -0.155
    cross_p = Vector((0.0, front_y - 0.012, cross_z))
    _add_beveled_box(bm_t, cross_p, (0.012, 0.010, 0.068), bevel=0.002)
    _add_beveled_box(bm_t, cross_p + Vector((0.0, 0.0, 0.014)), (0.044, 0.010, 0.012), bevel=0.002)

    # 2. Crimson front tabard + side stole strips (Cloak_Stole)
    bm_s = bmesh.new()
    def _proj_front(px: float, pz: float, off: float = 0.014) -> Vector:
        if robe_bvh is not None:
            hl, hn, _, _ = robe_bvh.ray_cast(Vector((px, -0.45, pz)), Vector((0.0, 1.0, 0.0)), 0.45)
            if hl is not None:
                return hl + Vector((0.0, -off, 0.0))
        return Vector((px, -0.14 - off, pz))

    t_rows, t_cols = 14, 6
    tgrid: list[list[bmesh.types.BMVert]] = []
    for r in range(t_rows + 1):
        tv = r / t_rows
        z = 1.18 - tv * (1.18 - 0.28)
        row_v = []
        for c in range(t_cols + 1):
            tu = (c / t_cols) * 2.0 - 1.0
            hw = 0.068 * (1.0 - 0.25 * max(0.0, (tv - 0.80) / 0.20))
            z_mod = z - (0.048 * (1.0 - abs(tu)) if r == t_rows else 0.0)
            row_v.append(bm_s.verts.new(_proj_front(tu * hw, z_mod, off=0.020)))
        tgrid.append(row_v)
    for r in range(t_rows):
        for c in range(t_cols):
            bm_s.faces.new((tgrid[r][c], tgrid[r][c + 1], tgrid[r + 1][c + 1], tgrid[r + 1][c]))

    bm_s.normal_update()
    s_mesh = bpy.data.meshes.new("Cloak_StoleMesh")
    bm_s.to_mesh(s_mesh)
    bm_s.free()
    for p in s_mesh.polygons:
        p.use_smooth = True
    stole_obj = bpy.data.objects.new("Cloak_Stole", s_mesh)
    bpy.context.scene.collection.objects.link(stole_obj)
    _apply_subsurf_solidify(stole_obj, sub_levels=0, thickness=0.0042, offset=1.0)
    stole_obj.data.materials.append(_make_robe_mat("StudioPriestCrimsonMat", (0.64, 0.16, 0.18, 1.0), roughness=0.64))

    t_mesh = bpy.data.meshes.new("MantleTrim_HardwareMesh")
    bm_t.to_mesh(t_mesh)
    bm_t.free()
    for p in t_mesh.polygons:
        p.use_smooth = True
    trim_obj = bpy.data.objects.new("MantleTrim_Hardware", t_mesh)
    bpy.context.scene.collection.objects.link(trim_obj)
    trim_obj.data.materials.append(_make_robe_mat("StudioCircletGoldMat", (0.86, 0.68, 0.26, 1.0), roughness=0.26, metallic=0.88))

    # Weight mantle & trim strictly to UpperChest/Neck (zero UpperArm distortion)
    for obj_m in (mantle_obj, trim_obj):
        obj_m.vertex_groups.clear()
        vg_uc = obj_m.vertex_groups.new(name="UpperChest")
        vg_nk = obj_m.vertex_groups.new(name="Neck")
        for vert in obj_m.data.vertices:
            t_nk = max(0.0, min(1.0, (vert.co.z - (neck_z - 0.05)) / 0.07))
            if t_nk > 0.01:
                vg_nk.add([vert.index], t_nk, "REPLACE")
            if 1.0 - t_nk > 0.01:
                vg_uc.add([vert.index], 1.0 - t_nk, "REPLACE")
        if arm_obj is not None:
            obj_m.parent = arm_obj
            amod = obj_m.modifiers.new("Armature", "ARMATURE")
            amod.object = arm_obj
    transfer_body_weights(stole_obj, body_obj, arm_obj, max_influences=4)
    _apply_leg_aware_skirt_weights(stole_obj, arm_obj, z_waist=0.82, z_knee=0.42, z_hem=0.23)
    return mantle_obj, stole_obj, trim_obj


def build_gnarled_mage_staff_meshes(
    name_wood: str = "Wep_RightStaffMesh",
    name_orb: str = "Wep_StaffOrbGlowMesh",
) -> tuple[bpy.types.Mesh, bpy.types.Mesh]:
    """Organic twisting wooden stave aligned with WeaponSocket +Y ending in curled crook + floating arcane crystal orb."""
    bm_w = bmesh.new()
    ctrl = [
        Vector((0.0, -0.52, 0.0)),
        Vector((0.012, -0.18, 0.008)),
        Vector((-0.010, 0.22, -0.006)),
        Vector((0.016, 0.56, 0.010)),
        Vector((0.0, 0.72, 0.045)),
        Vector((0.0, 0.84, 0.068)),
        Vector((0.0, 0.90, 0.018)),
        Vector((0.0, 0.83, -0.036)),
        Vector((0.0, 0.75, -0.018)),
    ]
    spine = _catmull_rom(ctrl, samples=26)
    radii = [0.017 - 0.006 * (i / (len(spine) - 1)) for i in range(len(spine))]
    _sweep_tapered_tube(bm_w, spine, radii, segs=10)
    # Grip wrap ferrule
    bmesh.ops.create_cone(
        bm_w, cap_ends=True, cap_tris=False, segments=10,
        radius1=0.020, radius2=0.020, depth=0.14,
        matrix=Matrix.Rotation(math.pi * 0.5, 4, "X"),
    )
    bm_w.normal_update()
    wood_mesh = bpy.data.meshes.new(name_wood)
    bm_w.to_mesh(wood_mesh)
    bm_w.free()
    for p in wood_mesh.polygons:
        p.use_smooth = True

    bm_o = bmesh.new()
    bmesh.ops.create_icosphere(bm_o, subdivisions=1, radius=0.036, matrix=Matrix.Translation((0.0, 0.805, 0.012)))
    orb_mesh = bpy.data.meshes.new(name_orb)
    bm_o.to_mesh(orb_mesh)
    bm_o.free()
    return wood_mesh, orb_mesh


def build_winged_caduceus_staff_meshes(
    name_staff: str = "Wep_RightStaffMesh",
    name_gem: str = "Wep_StaffJewelGlowMesh",
) -> tuple[bpy.types.Mesh, bpy.types.Mesh]:
    """Polished oak/gold caduceus staff with twin golden wings, intertwined scrolls & glowing jewel."""
    bm_s = bmesh.new()
    # Straight shaft (-0.52 .. +0.78 Y)
    bmesh.ops.create_cone(
        bm_s, cap_ends=True, cap_tris=False, segments=12,
        radius1=0.016, radius2=0.014, depth=1.30,
        matrix=Matrix.Translation((0.0, 0.13, 0.0)) @ Matrix.Rotation(math.pi * 0.5, 4, "X"),
    )
    # Spear finial tip (+0.78 .. +0.94 Y)
    bmesh.ops.create_cone(
        bm_s, cap_ends=True, cap_tris=False, segments=8,
        radius1=0.026, radius2=0.002, depth=0.16,
        matrix=Matrix.Translation((0.0, 0.86, 0.0)) @ Matrix.Rotation(math.pi * 0.5, 4, "X"),
    )
    # Twin intertwined helical scrolls
    for phase in (0.0, math.pi):
        pts = [
            Vector((math.cos(t * math.tau * 1.4 + phase) * 0.042, 0.54 + t * 0.24, math.sin(t * math.tau * 1.4 + phase) * 0.042))
            for t in [i / 18.0 for i in range(19)]
        ]
        _sweep_tapered_tube(bm_s, pts, [0.010] * len(pts), segs=6)
    # Sculpted outstretched angel wings (+Z / -Z)
    for sz in (-1.0, 1.0):
        for fi in range(3):
            length = 0.175 - fi * 0.028
            ang = math.radians(18.0 + fi * 14.0)
            p0 = Vector((0.0, 0.74 - fi * 0.018, sz * 0.025))
            p1 = Vector((0.0, 0.74 - fi * 0.018 + math.sin(ang) * length, sz * (0.025 + math.cos(ang) * length)))
            _sweep_tapered_tube(bm_s, [p0, p0.lerp(p1, 0.5) + Vector((0.0, 0.018, 0.0)), p1], [0.020, 0.016, 0.004], segs=6)

    bm_s.normal_update()
    staff_mesh = bpy.data.meshes.new(name_staff)
    bm_s.to_mesh(staff_mesh)
    bm_s.free()
    for p in staff_mesh.polygons:
        p.use_smooth = True

    bm_g = bmesh.new()
    bmesh.ops.create_icosphere(bm_g, subdivisions=2, radius=0.032, matrix=Matrix.Translation((0.0, 0.77, 0.0)))
    gem_mesh = bpy.data.meshes.new(name_gem)
    bm_g.to_mesh(gem_mesh)
    bm_g.free()
    return staff_mesh, gem_mesh


def build_belt_wand_holster_mesh(name: str = "RightSheathRodMesh") -> bpy.types.Mesh:
    """Compact hip leather holster with protruding copper focus rod."""
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=10,
        radius1=0.022, radius2=0.016, depth=0.22,
        matrix=Matrix.Translation((0.0, 0.08, 0.0)) @ Matrix.Rotation(math.pi * 0.5, 4, "X"),
    )
    bmesh.ops.create_uvsphere(bm, u_segments=10, v_segments=8, radius=0.020, matrix=Matrix.Translation((0.0, -0.055, 0.0)))
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def build_hip_prayer_tome_mesh(name: str = "RightSheathTomeMesh") -> bpy.types.Mesh:
    """Compact gold-clasped leather prayer tome slung at right hip."""
    bm = bmesh.new()
    _add_beveled_box(bm, Vector((0.085, 0.055, -0.012)), (0.095, 0.135, 0.032), bevel=0.005)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def build_arcane_focus_orb_mesh(name: str = "ArcaneFocusMesh") -> bpy.types.Mesh:
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.052)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def build_open_prayer_book_mesh(name: str = "PrayerBookMesh") -> bpy.types.Mesh:
    bm = bmesh.new()
    _add_beveled_box(bm, Vector((0.0, 0.02, -0.036)), (0.016, 0.13, 0.095), rot=Matrix.Rotation(math.radians(24.0), 4, "Y"), bevel=0.003)
    _add_beveled_box(bm, Vector((0.0, 0.02, 0.036)), (0.016, 0.13, 0.095), rot=Matrix.Rotation(math.radians(-24.0), 4, "Y"), bevel=0.003)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh
