"""Unified non-overlapping UV atlas packing + 1024px Cycles Tangent Normal & Packed Cavity/AO/Edge bake.

Produces two PNGs sharing TEXCOORD_0:
  - <prefix>_normal.png    (Tangent-Space Normal Map, Non-Color)
  - <prefix>_cavity_ao.png (R=Cycles AO, G=Crevice Wash Mask, B=Sharp Edge Drybrush Mask)
and wires them into glTF 2.0 `normalTexture` + `occlusionTexture` (for Godot 4.7 StandardMaterial3D & Paintshop).
"""

from __future__ import annotations

import math
from pathlib import Path

import bmesh
import bpy
import numpy as np


def _ensure_single_uvmap(obj: bpy.types.Object) -> None:
    if obj.data is None:
        return
    while len(obj.data.uv_layers) > 1:
        obj.data.uv_layers.remove(obj.data.uv_layers[-1])
    if len(obj.data.uv_layers) == 0:
        obj.data.uv_layers.new(name="UVMap")
    else:
        obj.data.uv_layers[0].name = "UVMap"
    obj.data.uv_layers.active_index = 0


def pack_unified_paint_uvs(
    mesh_objects: list[bpy.types.Object],
    margin: float = 0.010,
) -> None:
    """Unwrap and pack each mesh into its own non-overlapping tile slot inside [0,1]^2 on UVMap."""
    n = len(mesh_objects)
    if n == 0:
        return
    cols = math.ceil(math.sqrt(n))
    rows = math.ceil(n / cols)
    cell_w = 1.0 / cols
    cell_h = 1.0 / rows

    for idx, obj in enumerate(mesh_objects):
        _ensure_single_uvmap(obj)
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.02, scale_to_bounds=True)
        bpy.ops.object.mode_set(mode="OBJECT")

        col = idx % cols
        row = idx // cols
        u0 = col * cell_w + margin
        v0 = row * cell_h + margin
        uw = max(0.01, cell_w - 2.0 * margin)
        vh = max(0.01, cell_h - 2.0 * margin)

        uv_data = obj.data.uv_layers[0].data
        for luv in uv_data:
            luv.uv.x = u0 + luv.uv.x * uw
            luv.uv.y = v0 + luv.uv.y * vh


def _bake_vertex_ao_fallback(mesh_objects: list[bpy.types.Object]) -> None:
    """Write subtle local curvature COLOR_0 attribute so non-textured viewers retain sculpt depth."""
    for obj in mesh_objects:
        mesh = obj.data
        if mesh is None:
            continue
        attr = mesh.color_attributes.get("Col") or mesh.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.normal_update()
        vert_curv = []
        for v in bm.verts:
            if not v.link_edges:
                vert_curv.append(0.75)
                continue
            avg_dot = sum(v.normal.dot(e.other_vert(v).normal) for e in v.link_edges) / len(v.link_edges)
            # Subtle concavity shading
            val = max(0.32, min(0.98, 0.72 + (1.0 - avg_dot) * 0.45))
            vert_curv.append(val)
        bm.free()
        for poly in mesh.polygons:
            for li in poly.loop_indices:
                vi = mesh.loops[li].vertex_index
                c = vert_curv[vi]
                attr.data[li].color = (c, c, c, 1.0)


def _attach_bake_target_node(mesh_objects: list[bpy.types.Object], img: bpy.types.Image) -> list[tuple[bpy.types.Material, bpy.types.Node]]:
    added = []
    seen_mats = set()
    for obj in mesh_objects:
        if obj.data is None:
            continue
        if len(obj.data.materials) == 0:
            mat = bpy.data.materials.new(f"{obj.name}_BakeMat")
            mat.use_nodes = True
            obj.data.materials.append(mat)
        for mat in obj.data.materials:
            if mat is None or mat.name in seen_mats:
                continue
            seen_mats.add(mat.name)
            mat.use_nodes = True
            nt = mat.node_tree
            node = nt.nodes.new("ShaderNodeTexImage")
            node.image = img
            for n in nt.nodes:
                n.select = False
            node.select = True
            nt.nodes.active = node
            added.append((mat, node))
    return added


def _remove_bake_nodes(added: list[tuple[bpy.types.Material, bpy.types.Node]]) -> None:
    for mat, node in added:
        try:
            mat.node_tree.nodes.remove(node)
        except Exception:
            pass


def _pack_cavity_ao_image(normal_img: bpy.types.Image, ao_img: bpy.types.Image, out_path: Path) -> bpy.types.Image:
    """Pack R=Cycles AO, G=Crevice Wash mask, B=Normal-gradient Edge Drybrush mask."""
    w, h = ao_img.size[0], ao_img.size[1]
    ao_arr = np.empty(w * h * 4, dtype=np.float32)
    ao_img.pixels.foreach_get(ao_arr)
    ao = ao_arr.reshape((h, w, 4))[:, :, 0]

    nrm_arr = np.empty(w * h * 4, dtype=np.float32)
    normal_img.pixels.foreach_get(nrm_arr)
    nrm = nrm_arr.reshape((h, w, 4))[:, :, :3]

    # Crevice mask (G): smooth pooling where AO drops below 0.72
    crevice = np.clip((0.72 - ao) / 0.48, 0.0, 1.0)
    crevice = crevice * crevice * (3.0 - 2.0 * crevice)

    # Edge drybrush mask (B): normal-map high-pass gradient + high AO exposure
    gx = np.abs(np.diff(nrm, axis=1, prepend=nrm[:, :1, :])).sum(axis=2)
    gy = np.abs(np.diff(nrm, axis=0, prepend=nrm[:1, :, :])).sum(axis=2)
    edge = np.clip((gx + gy) * 2.8, 0.0, 1.0) * np.clip((ao - 0.35) / 0.55, 0.15, 1.0)

    packed = np.ones((h, w, 4), dtype=np.float32)
    packed[:, :, 0] = np.clip(ao, 0.05, 1.0)
    packed[:, :, 1] = np.clip(crevice, 0.0, 1.0)
    packed[:, :, 2] = np.clip(edge, 0.0, 1.0)

    cav_img = bpy.data.images.new(out_path.stem, width=w, height=h, alpha=False)
    cav_img.colorspace_settings.name = "Non-Color"
    cav_img.pixels.foreach_set(packed.ravel())
    cav_img.filepath_raw = str(out_path)
    cav_img.file_format = "PNG"
    cav_img.save()
    return cav_img


def bake_character_detail_maps(
    mesh_objects: list[bpy.types.Object],
    out_dir: Path,
    prefix: str = "hero",
    resolution: int = 1024,
    samples: int = 8,
) -> tuple[bpy.types.Image, bpy.types.Image]:
    """Bake shared Tangent-Space Normal + Packed Cavity/AO/Edge maps via headless Cycles CPU."""
    out_dir.mkdir(parents=True, exist_ok=True)
    _bake_vertex_ao_fallback(mesh_objects)

    scene = bpy.context.scene
    prev_engine = scene.render.engine
    prev_samples = scene.cycles.samples
    prev_device = scene.cycles.device
    prev_denoise = scene.cycles.use_denoising
    prev_frame = scene.frame_current

    scene.frame_set(1)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = False
    scene.render.bake.margin = 6
    scene.render.bake.use_clear = True

    norm_path = out_dir / f"{prefix}_normal.png"
    ao_raw_path = out_dir / f"{prefix}_ao_raw.png"
    cav_path = out_dir / f"{prefix}_cavity_ao.png"

    norm_img = bpy.data.images.new(norm_path.stem, width=resolution, height=resolution, alpha=False)
    norm_img.colorspace_settings.name = "Non-Color"
    ao_img = bpy.data.images.new(ao_raw_path.stem, width=resolution, height=resolution, alpha=False)
    ao_img.colorspace_settings.name = "Non-Color"

    # Hide armature modifiers temporarily so bake captures clean rest geometry
    hidden_mods = []
    for obj in mesh_objects:
        for m in obj.modifiers:
            if m.type == "ARMATURE" and m.show_render:
                hidden_mods.append(m)
                m.show_render = False
                m.show_viewport = False

    try:
        bpy.ops.object.select_all(action="DESELECT")
        for obj in mesh_objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = mesh_objects[0]

        # 1. Tangent-Space Normal Bake
        added = _attach_bake_target_node(mesh_objects, norm_img)
        scene.render.bake.normal_space = "TANGENT"
        bpy.ops.object.bake(type="NORMAL", margin=6, use_clear=True)
        _remove_bake_nodes(added)
        norm_img.filepath_raw = str(norm_path)
        norm_img.file_format = "PNG"
        norm_img.save()

        # 2. Cycles Ambient Occlusion Bake
        added = _attach_bake_target_node(mesh_objects, ao_img)
        bpy.ops.object.bake(type="AO", margin=6, use_clear=True)
        _remove_bake_nodes(added)
        ao_img.filepath_raw = str(ao_raw_path)
        ao_img.file_format = "PNG"
        ao_img.save()

        cav_img = _pack_cavity_ao_image(norm_img, ao_img, cav_path)
        bpy.data.images.remove(ao_img)
        ao_raw_path.unlink(missing_ok=True)
        return norm_img, cav_img
    finally:
        for m in hidden_mods:
            m.show_render = True
            m.show_viewport = True
        scene.render.engine = prev_engine
        scene.cycles.samples = prev_samples
        scene.cycles.device = prev_device
        scene.cycles.use_denoising = prev_denoise
        scene.frame_set(prev_frame)


def _get_or_create_gltf_output_group() -> bpy.types.NodeTree:
    ng = bpy.data.node_groups.get("glTF Material Output")
    if ng is not None:
        return ng
    ng = bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
    ng.interface.new_socket("Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
    return ng


def apply_baked_maps_to_materials(
    mesh_objects: list[bpy.types.Object],
    normal_img: bpy.types.Image,
    cavity_img: bpy.types.Image,
) -> None:
    """Pack and wire baked Normal + Cavity/AO maps so glTF exports both normalTexture & occlusionTexture."""
    try:
        normal_img.pack()
        cavity_img.pack()
    except Exception:
        pass
    gltf_ng = _get_or_create_gltf_output_group()

    seen = set()
    for obj in mesh_objects:
        if obj.data is None:
            continue
        for mat in obj.data.materials:
            if mat is None or mat.name in seen:
                continue
            seen.add(mat.name)
            mat.use_nodes = True
            nt = mat.node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is None:
                continue

            # Normal map wiring -> glTF normalTexture
            n_tex = nt.nodes.new("ShaderNodeTexImage")
            n_tex.image = normal_img
            n_tex.image.colorspace_settings.name = "Non-Color"
            n_map = nt.nodes.new("ShaderNodeNormalMap")
            n_map.inputs["Strength"].default_value = 1.0
            nt.links.new(n_tex.outputs["Color"], n_map.inputs["Color"])
            nt.links.new(n_map.outputs["Normal"], bsdf.inputs["Normal"])

            # Cavity/AO wiring -> glTF Material Output -> Occlusion (exports full RGB texture)
            ao_tex = nt.nodes.new("ShaderNodeTexImage")
            ao_tex.image = cavity_img
            ao_tex.image.colorspace_settings.name = "Non-Color"
            ao_grp = nt.nodes.new("ShaderNodeGroup")
            ao_grp.node_tree = gltf_ng
            nt.links.new(ao_tex.outputs["Color"], ao_grp.inputs["Occlusion"])
