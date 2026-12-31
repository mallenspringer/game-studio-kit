"""Conformal sculpted tabletop garments with lockstep DATA_TRANSFER weight binding.

Semantic mesh names match JobTower's Paintshop MiniatureZoneCatalog:
  Armor_Tunic, Legs_Trousers, Boots, Hands_Bracers, Belt_Gear, Head_Hood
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

    # Guarantee zero unweighted vertices
    unweighted = [v.index for v in garment_obj.data.vertices if not any(g.weight > 1e-4 for g in v.groups)]
    if unweighted:
        hips_vg = garment_obj.vertex_groups.get("Hips") or garment_obj.vertex_groups.new(name="Hips")
        hips_vg.add(unweighted, 1.0, "REPLACE")

    garment_obj.parent = arm_obj
    amod = garment_obj.modifiers.new("Armature", "ARMATURE")
    amod.object = arm_obj


def extract_conformal_shell(
    body_obj: bpy.types.Object,
    name: str,
    predicate: Callable[[Vector], bool],
    offset_m: float = 0.008,
    thickness_m: float = 0.004,
    sculpt_fn: Callable[[Vector, Vector], Vector] | None = None,
    material: bpy.types.Material | None = None,
    arm_obj: bpy.types.Object | None = None,
) -> bpy.types.Object:
    """Extract a conformal shell from body_obj polygons, push outward, sculpt folds, thicken & skin."""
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

    # Smooth extracted quad-cutout borders so collars, sleeves, and boot cuffs have clean rims
    sm_mod = obj.modifiers.new("SmoothBorders", "SMOOTH")
    sm_mod.factor = 0.55
    sm_mod.iterations = 4
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=sm_mod.name)

    if thickness_m > 0.0005:
        sol = obj.modifiers.new("Solidify", "SOLIDIFY")
        sol.thickness = thickness_m
        sol.offset = 1.0
        bpy.ops.object.modifier_apply(modifier=sol.name)

    if material is not None:
        obj.data.materials.append(material)

    transfer_body_weights(obj, body_obj, arm_obj)
    return obj


def build_tunic_jerkin(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None) -> bpy.types.Object:
    """Fitted leather jerkin with subtle vertical cloth seams & flared lower skirt hem."""
    def pred(p: Vector) -> bool:
        return 0.72 <= p.z <= 1.29 and abs(p.x) <= 0.24

    def sculpt(p: Vector, n: Vector) -> Vector:
        # Gentle vertical tailoring creases on torso + flared skirt ripples near waist/hem
        pleat = 0.0
        if p.z < 0.88:
            t = (0.88 - p.z) / 0.16
            pleat = math.sin(math.atan2(p.x, p.y) * 9.0) * 0.0065 * t + t * 0.012
        seam = 0.0028 * math.exp(-((abs(p.x) - 0.085) / 0.014) ** 2)
        return p + n * (pleat + seam)

    return extract_conformal_shell(
        body_obj,
        "Armor_Tunic",
        pred,
        offset_m=0.009,
        thickness_m=0.0045,
        sculpt_fn=sculpt,
        material=_make_mat("StudioTunicMat", (0.28, 0.26, 0.24, 1.0), 0.54),
        arm_obj=arm_obj,
    )


def build_trousers(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None) -> bpy.types.Object:
    """Fitted trousers from waist to calf with subtle knee flexion folds."""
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
        material=_make_mat("StudioTrousersMat", (0.23, 0.24, 0.27, 1.0), 0.62),
        arm_obj=arm_obj,
    )


def build_laced_boots(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None) -> bpy.types.Object:
    """Sculpted tall miniature boots with thick soles, fold-over cuffs, and raised crisscross laces."""
    def pred(p: Vector) -> bool:
        return p.z <= 0.34 and abs(p.x) <= 0.19

    def sculpt(p: Vector, n: Vector) -> Vector:
        extra = 0.0
        # Flared fold-over top cuff
        if p.z > 0.29:
            extra += 0.0085 * ((p.z - 0.29) / 0.05)
        # Raised sole welt near ground
        if p.z < 0.028:
            extra += 0.0045
        # Crisp crisscross bootlaces along front shin (-Y face)
        if 0.075 <= p.z <= 0.28 and p.y < -0.025:
            local_x = abs(p.x) - 0.09
            if abs(local_x) < 0.028:
                lace = abs(math.sin((p.z * 78.0) + local_x * 42.0))
                lace2 = abs(math.sin((p.z * 78.0) - local_x * 42.0))
                if lace > 0.88 or lace2 > 0.88:
                    extra += 0.0045
        return p + n * extra

    return extract_conformal_shell(
        body_obj,
        "Boots",
        pred,
        offset_m=0.0075,
        thickness_m=0.004,
        sculpt_fn=sculpt,
        material=_make_mat("StudioBootsMat", (0.24, 0.20, 0.18, 1.0), 0.48),
        arm_obj=arm_obj,
    )


def build_bracers_and_gloves(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None) -> bpy.types.Object:
    """Fitted forearm bracers with raised strap ridges + fingerless cuffs."""
    def pred(p: Vector) -> bool:
        return abs(p.x) >= 0.27 and 0.80 <= p.z <= 1.12

    def sculpt(p: Vector, n: Vector) -> Vector:
        strap = 0.0038 if (abs(abs(p.x) - 0.31) < 0.008 or abs(abs(p.x) - 0.37) < 0.008) else 0.0
        return p + n * strap

    return extract_conformal_shell(
        body_obj,
        "Hands_Bracers",
        pred,
        offset_m=0.006,
        thickness_m=0.003,
        sculpt_fn=sculpt,
        material=_make_mat("StudioBracersMat", (0.26, 0.22, 0.19, 1.0), 0.50),
        arm_obj=arm_obj,
    )


def build_belt_and_pouches(body_obj: bpy.types.Object, arm_obj: bpy.types.Object | None = None) -> bpy.types.Object:
    """Thick waist leather belt with beveled buckle + dual hip utility pouches."""
    bm = bmesh.new()
    belt_z = 0.855
    belt_h = 0.044
    segs = 32
    rx, ry = 0.138, 0.106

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

    # Beveled front buckle
    b_res = bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, -ry - 0.012, belt_z)) @ Matrix.Diagonal((0.056, 0.020, 0.054, 1.0)))
    bmesh.ops.bevel(bm, geom=b_res["verts"][:] + list({e for v in b_res["verts"] for e in v.link_edges}), offset=0.004, segments=2, affect="EDGES")

    # Dual hip pouches
    for sx in (-1.0, 1.0):
        p_res = bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((sx * (rx + 0.022), 0.005, belt_z - 0.055)) @ Matrix.Diagonal((0.048, 0.068, 0.072, 1.0)))
        bmesh.ops.bevel(bm, geom=p_res["verts"][:] + list({e for v in p_res["verts"] for e in v.link_edges}), offset=0.008, segments=2, affect="EDGES")

    mesh = bpy.data.meshes.new("Belt_GearMesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new("Belt_Gear", mesh)
    bpy.context.scene.collection.objects.link(obj)
    sol = obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.006
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=sol.name)

    obj.data.materials.append(_make_mat("StudioBeltMat", (0.30, 0.25, 0.20, 1.0), 0.44))
    transfer_body_weights(obj, body_obj, arm_obj)
    return obj


def build_hood_cowl(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    pulled_up: bool = False,
) -> bpy.types.Object:
    """Draped shoulder mantle/cowl with layered folds (down behind neck so sculpted hair shines)."""
    def pred(p: Vector) -> bool:
        if pulled_up:
            return p.z >= 1.21 and (p.y > -0.02 or p.z > 1.46 or abs(p.x) > 0.075)
        return 1.21 <= p.z <= 1.345 and abs(p.x) <= 0.22

    def sculpt(p: Vector, n: Vector) -> Vector:
        ang = math.atan2(p.x, p.y)
        fold = math.sin(ang * 7.0 + p.z * 26.0) * 0.0065
        return p + n * fold

    return extract_conformal_shell(
        body_obj,
        "Head_Hood",
        pred,
        offset_m=0.015,
        thickness_m=0.006,
        sculpt_fn=sculpt,
        material=_make_mat("StudioHoodMat", (0.24, 0.27, 0.31, 1.0), 0.60),
        arm_obj=arm_obj,
    )
