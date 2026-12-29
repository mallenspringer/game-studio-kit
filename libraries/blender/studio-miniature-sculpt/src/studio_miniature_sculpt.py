"""studio-miniature-sculpt — Reusable headless Blender 5.2+ Tabletop Miniature Sculpting Library.

4-stage procedural sculpting & painting pipeline (zero VIEW_3D UI context required):
  1. Voxel-Remesh Organic Anatomy: fuse overlapping muscle/garment volumes via
     REMESH(VOXEL) -> SMOOTH -> DECIMATE, then assign clean post-remesh UVs.
  2. Real Headless Cloth Simulation: pin garment tops via vertex group, collide
     against a manifold voxel mannequin, apply directional WIND, step frame_set()
     headlessly, transform back into parent local space, and SOLIDIFY for resin thickness.
  3. Shrinkwrap Conformal Gear: project straps, baldrics, belts, spaulders & cuffs
     directly onto the sculpted anatomy with OUTSIDE_SURFACE offset + SOLIDIFY + BEVEL.
  4. Whole-Character BVHTree Paint Bake: cast 32 Fibonacci-hemisphere rays for deep
     cool oil-wash contact AO + discrete convex curvature for warm 'Eavy Metal edge
     highlights + zenithal hue ramp baked into BYTE_COLOR corner attribute 'Color' (COLOR_0).

Compatible with Blender 5.2 LTS (uses bundled NumPy + mathutils.bvhtree.BVHTree).
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path
from typing import Callable, Sequence

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

PNG_SIG = b"\x89PNG\r\n\x1a\n"
_GENERATED_STEMS: set[str] = set()


# ---------------------------------------------------------------------------
# Color & Hierarchy Helpers
# ---------------------------------------------------------------------------

def rgba(hex_or_rgb: str | tuple[float, float, float], alpha: float = 1.0) -> tuple[float, float, float, float]:
    if isinstance(hex_or_rgb, str):
        s = hex_or_rgb.lstrip("#")
        r = int(s[0:2], 16) / 255.0
        g = int(s[2:4], 16) / 255.0
        b = int(s[4:6], 16) / 255.0
        return (pow(r, 2.2), pow(g, 2.2), pow(b, 2.2), alpha)
    return (hex_or_rgb[0], hex_or_rgb[1], hex_or_rgb[2], alpha)


def collect_hierarchy(root_objs: Sequence[bpy.types.Object]) -> list[bpy.types.Object]:
    out: list[bpy.types.Object] = []
    stack = list(root_objs)
    seen: set[int] = set()
    while stack:
        obj = stack.pop()
        if obj is None or obj.as_pointer() in seen:
            continue
        seen.add(obj.as_pointer())
        out.append(obj)
        stack.extend(obj.children)
    return out


# ---------------------------------------------------------------------------
# Fast Vectorized NumPy PNG & Noise Helpers
# ---------------------------------------------------------------------------

def _chunk(ctype: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)


def _write_png_rgb_np(path: Path, rgb_u8: np.ndarray) -> None:
    h, w, _ = rgb_u8.shape
    raw = np.empty((h, w * 3 + 1), dtype=np.uint8)
    raw[:, 0] = 0
    raw[:, 1:] = rgb_u8.reshape(h, w * 3)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    idat = zlib.compress(raw.tobytes(), level=6)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PNG_SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b""))


def _smoothstep(edge0, edge1, x: np.ndarray) -> np.ndarray:
    diff = edge1 - edge0
    safe_diff = np.where(np.abs(diff) < 1e-6, 1e-6, diff)
    t = np.clip((x - edge0) / safe_diff, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _hash2_np(ix: np.ndarray, iy: np.ndarray, seed: int) -> np.ndarray:
    n = (
        ix.astype(np.uint32) * np.uint32(374761393)
        + iy.astype(np.uint32) * np.uint32(668265263)
        + np.uint32((seed * 1442695041) & 0xFFFFFFFF)
    )
    n = (n ^ (n >> np.uint32(13))) * np.uint32(1274126177)
    n = n ^ (n >> np.uint32(16))
    return (n & np.uint32(0xFFFFFF)).astype(np.float32) / float(0x1000000)


def _tile_noise_np(u: np.ndarray, v: np.ndarray, freq_x: int, freq_y: int, seed: int) -> np.ndarray:
    fx = u * freq_x
    fy = v * freq_y
    ix = np.floor(fx).astype(np.int64)
    iy = np.floor(fy).astype(np.int64)
    tx = fx - ix
    ty = fy - iy
    tx = tx * tx * (3.0 - 2.0 * tx)
    ty = ty * ty * (3.0 - 2.0 * ty)
    x0, y0 = ix % freq_x, iy % freq_y
    x1, y1 = (ix + 1) % freq_x, (iy + 1) % freq_y
    a = _hash2_np(x0, y0, seed)
    b = _hash2_np(x1, y0, seed)
    c = _hash2_np(x0, y1, seed)
    d = _hash2_np(x1, y1, seed)
    return (a + (b - a) * tx) * (1.0 - ty) + (c + (d - c) * tx) * ty


def _fbm_np(u: np.ndarray, v: np.ndarray, fx: int, fy: int, seed: int) -> np.ndarray:
    return (
        _tile_noise_np(u, v, fx, fy, seed) * 0.54
        + _tile_noise_np(u, v, fx * 2, fy * 2, seed + 17) * 0.30
        + _tile_noise_np(u, v, fx * 4, fy * 4, seed + 37) * 0.16
    )


def _blend_layer(canvas: np.ndarray, color: Sequence[float], alpha: np.ndarray) -> np.ndarray:
    a = np.clip(alpha, 0.0, 1.0)[..., None]
    col = np.array(color, dtype=np.float32)[None, None, :]
    return canvas * (1.0 - a) + col * a


def _emit_triplet_np(
    tex_dir: Path,
    stem: str,
    alb_rgb: np.ndarray,
    height: np.ndarray,
    r_min: float,
    r_max: float,
    n_str: float,
) -> tuple[Path, Path, Path]:
    p_alb = tex_dir / f"{stem}_albedo.png"
    p_nrm = tex_dir / f"{stem}_normal.png"
    p_rgh = tex_dir / f"{stem}_roughness.png"

    _write_png_rgb_np(p_alb, np.clip(alb_rgb * 255.0 + 0.5, 0, 255).astype(np.uint8))

    tl = np.roll(np.roll(height, 1, axis=0), 1, axis=1)
    tc = np.roll(height, 1, axis=0)
    tr = np.roll(np.roll(height, 1, axis=0), -1, axis=1)
    ml = np.roll(height, 1, axis=1)
    mr = np.roll(height, -1, axis=1)
    bl = np.roll(np.roll(height, -1, axis=0), 1, axis=1)
    bc = np.roll(height, -1, axis=0)
    br = np.roll(np.roll(height, -1, axis=0), -1, axis=1)
    gx = (tr + 2.0 * mr + br) - (tl + 2.0 * ml + bl)
    gy = (bl + 2.0 * bc + br) - (tl + 2.0 * tc + tr)
    nx, ny, nz = -gx * n_str, -gy * n_str, np.ones_like(height)
    inv = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    nrm = np.stack((nx * inv * 0.5 + 0.5, ny * inv * 0.5 + 0.5, nz * inv * 0.5 + 0.5), axis=-1)
    _write_png_rgb_np(p_nrm, np.clip(nrm * 255.0 + 0.5, 0, 255).astype(np.uint8))

    r_val = np.clip(r_min + (1.0 - height) * (r_max - r_min), 0.0, 1.0)
    _write_png_rgb_np(p_rgh, np.clip(np.stack((r_val, r_val, r_val), axis=-1) * 255.0 + 0.5, 0, 255).astype(np.uint8))
    return p_alb, p_nrm, p_rgh


# ---------------------------------------------------------------------------
# Painterly Tabletop Miniature Texture Suite
# ---------------------------------------------------------------------------

def generate_heroic_face_map(
    tex_dir: Path,
    stem: str = "mini_face_heroic_thief",
    iris_low_rgb: tuple[float, float, float] = (0.96, 0.70, 0.22),
    iris_high_rgb: tuple[float, float, float] = (0.52, 0.26, 0.07),
    brow_rgb: tuple[float, float, float] = (0.20, 0.12, 0.08),
    skin_base_rgb: tuple[float, float, float] = (0.935, 0.768, 0.640),
    eye_span_x: float = 0.068,
    eye_height: float = 0.036,
    eye_center_v: float = 0.535,
    eye_offset_u: float = 0.155,
) -> tuple[Path, Path]:
    """Generate a 512x512 heroic tabletop miniature painted face map + 256x256 roughness map.

    Calibrated for realistic-heroic ~4.8-head proportions (sharp, focused eyes recessed
    beneath a shadowed brow — not oversized bobblehead anime eyes).
    """
    p_alb = tex_dir / f"{stem}_albedo.png"
    p_rgh = tex_dir / f"{stem}_roughness.png"
    if stem in _GENERATED_STEMS and p_alb.exists() and p_rgh.exists():
        return p_alb, p_rgh

    size = 512
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    u = (xx + 0.5) / size
    v = 1.0 - (yy + 0.5) / size

    brush = _fbm_np(u, v, 6, 14, 101)
    micro = _tile_noise_np(u, v, 24, 24, 202)
    skin = np.empty((size, size, 3), dtype=np.float32)
    skin[..., 0] = skin_base_rgb[0] + (brush - 0.5) * 0.030 + (micro - 0.5) * 0.010
    skin[..., 1] = skin_base_rgb[1] + (brush - 0.5) * 0.028 + (micro - 0.5) * 0.010
    skin[..., 2] = skin_base_rgb[2] + (brush - 0.5) * 0.026 + (micro - 0.5) * 0.010

    # Deep moody brow/temple/hollow-cheek oil-wash shading for tabletop miniature contrast
    side_dist = np.abs(u - 0.5) * 2.0
    temple_ao = _smoothstep(0.42, 0.95, side_dist) * 0.34
    brow_ao = np.exp(-(((v - (eye_center_v + 0.042)) / 0.055) ** 2)) * (1.0 - _smoothstep(0.32, 0.48, np.abs(u - 0.5))) * 0.30
    forehead_ao = _smoothstep(0.68, 0.98, v) * 0.32
    jaw_ao = (1.0 - _smoothstep(0.08, 0.36, v)) * 0.24
    skin = _blend_layer(skin, (0.50, 0.34, 0.32), np.clip(temple_ao + brow_ao + forehead_ao + jaw_ao, 0.0, 0.48))

    # Crisp sunlit highlight on nasal bridge, cheekbones & center forehead
    nose_hi = np.exp(-(((u - 0.5) / 0.042) ** 2 + ((v - 0.44) / 0.085) ** 2)) * 0.26
    cheek_hi = (
        np.exp(-(((u - 0.27) / 0.095) ** 2 + ((v - 0.435) / 0.048) ** 2))
        + np.exp(-(((u - 0.73) / 0.095) ** 2 + ((v - 0.435) / 0.048) ** 2))
    )
    skin = _blend_layer(skin, (1.00, 0.91, 0.82), np.clip(nose_hi + cheek_hi * 0.14, 0.0, 0.34))

    # Subtle weathered rose warmth across upper cheeks & nose bridge
    blush = (
        np.exp(-(((u - 0.26) / 0.115) ** 2 + ((v - 0.42) / 0.048) ** 2)) * 0.26
        + np.exp(-(((u - 0.74) / 0.115) ** 2 + ((v - 0.42) / 0.048) ** 2)) * 0.26
        + np.exp(-(((u - 0.50) / 0.10) ** 2 + ((v - 0.42) / 0.032) ** 2)) * 0.12
    )
    skin = _blend_layer(skin, (0.86, 0.44, 0.40), np.clip(blush, 0.0, 0.34))

    # Nose tip cast shadow
    nose_sh = np.exp(-(((u - 0.50) / 0.042) ** 2 + ((v - 0.375) / 0.018) ** 2)) * 0.34
    skin = _blend_layer(skin, (0.48, 0.30, 0.28), nose_sh)

    # Focused, sharp heroic eyes
    for cx, sgn in ((0.5 - eye_offset_u, -1.0), (0.5 + eye_offset_u, 1.0)):
        lx = (u - cx) * sgn  # + outward
        ly = v - eye_center_v

        # Recessed eyelid crease shadow
        crease_y = eye_height * 1.18 - 0.010 * lx / max(0.01, eye_span_x) - 0.030 * (lx / max(0.01, eye_span_x * 1.2)) ** 2
        crease_m = np.exp(-((ly - crease_y) / 0.0065) ** 2) * (1.0 - _smoothstep(eye_span_x * 0.9, eye_span_x * 1.4, np.abs(lx)))
        skin = _blend_layer(skin, (0.42, 0.26, 0.24), crease_m * 0.46)

        tilt_y = ly + lx * 0.14  # sharp focused inward tilt
        rad_t = np.sqrt(np.maximum(0.0, 1.0 - (lx / eye_span_x) ** 2))
        top_curve = eye_height * rad_t
        bot_curve = -eye_height * 0.72 * rad_t
        eye_mask = (
            _smoothstep(0.003, -0.003, np.maximum(tilt_y - top_curve, bot_curve - tilt_y))
            * _smoothstep(eye_span_x + 0.003, eye_span_x - 0.003, np.abs(lx))
        )

        # Cream sclera with deep upper-lid cast shadow
        sclera = np.full((size, size, 3), (0.94, 0.93, 0.90), dtype=np.float32)
        lid_sh = _smoothstep(0.000, eye_height * 0.92, tilt_y)
        sclera = _blend_layer(sclera, (0.56, 0.60, 0.70), lid_sh * 0.68)
        skin = skin * (1.0 - eye_mask[..., None]) + sclera * eye_mask[..., None]

        # Compact heroic iris (sharp gaze)
        ix_c = lx + 0.006 * (-sgn)
        iy_c = ly - 0.002
        ir_rx = eye_span_x * 0.48
        ir_ry = eye_height * 0.96
        ir_d = np.sqrt((ix_c / ir_rx) ** 2 + (iy_c / ir_ry) ** 2)
        ang = np.arctan2(iy_c, ix_c)
        iris_mask = _smoothstep(1.03, 0.92, ir_d) * eye_mask

        iris_t = np.clip((iy_c + ir_ry) / (2.0 * ir_ry), 0.0, 1.0)
        iris_col = np.empty((size, size, 3), dtype=np.float32)
        for ch in range(3):
            iris_col[..., ch] = iris_low_rgb[ch] * (1.0 - iris_t) + iris_high_rgb[ch] * iris_t

        stri = 0.5 + 0.5 * np.sin(ang * 20.0 + ir_d * 2.5)
        iris_col = _blend_layer(iris_col, (1.0, 0.88, 0.42), stri * _smoothstep(0.32, 0.68, ir_d) * (1.0 - _smoothstep(0.75, 0.95, ir_d)) * 0.28)
        cres = np.exp(-(((ix_c) / (ir_rx * 0.72)) ** 2 + ((iy_c + ir_ry * 0.52) / (ir_ry * 0.28)) ** 2))
        iris_col = _blend_layer(iris_col, (1.0, 0.94, 0.58), cres * 0.72)
        limbal = _smoothstep(0.72, 0.94, ir_d)
        iris_col = _blend_layer(iris_col, (0.10, 0.06, 0.04), limbal * 0.90)
        iris_col = _blend_layer(iris_col, (0.14, 0.07, 0.04), _smoothstep(ir_ry * 0.25, ir_ry * 0.90, iy_c) * 0.58)
        skin = skin * (1.0 - iris_mask[..., None]) + iris_col * iris_mask[..., None]

        # Crisp dark pupil
        pup_d = np.sqrt((ix_c / (ir_rx * 0.46)) ** 2 + ((iy_c + 0.001) / (ir_ry * 0.46)) ** 2)
        skin = _blend_layer(skin, (0.05, 0.04, 0.06), _smoothstep(1.06, 0.84, pup_d) * eye_mask)

        # Twin crisp specular catchlights
        c1_d = np.sqrt(((ix_c + ir_rx * 0.36) / (ir_rx * 0.26)) ** 2 + ((iy_c - ir_ry * 0.36) / (ir_ry * 0.22)) ** 2)
        c2_d = np.sqrt(((ix_c - ir_rx * 0.34) / (ir_rx * 0.14)) ** 2 + ((iy_c + ir_ry * 0.34) / (ir_ry * 0.14)) ** 2)
        catch = np.clip(_smoothstep(1.05, 0.55, c1_d) + _smoothstep(1.05, 0.50, c2_d) * 0.82, 0.0, 1.0) * eye_mask
        skin = _blend_layer(skin, (1.0, 0.99, 0.96), catch)

        # Crisp dark-espresso upper lash line
        lash_half = eye_span_x + 0.012
        wing_lift = np.maximum(0.0, lx - eye_span_x * 0.65) * 0.32
        lash_y = top_curve + wing_lift + 0.0025
        lash_th = 0.009 + 0.005 * _smoothstep(-0.02, 0.06, lx) * (1.0 - _smoothstep(eye_span_x, lash_half, lx))
        lash_m = (
            _smoothstep(lash_th, lash_th * 0.35, np.abs(tilt_y - lash_y))
            * _smoothstep(lash_half, eye_span_x * 0.94, np.abs(lx))
            * (tilt_y > 0.001).astype(np.float32)
        )
        skin = _blend_layer(skin, (0.09, 0.05, 0.04), lash_m)

        # Determined sharp eyebrow hugging closely above the brow shadow
        brow_x = lx + 0.006
        brow_y = eye_height * 1.85 + 0.018 * (brow_x / max(0.01, eye_span_x)) - 0.018 * ((brow_x - 0.015) / max(0.01, eye_span_x * 1.2)) ** 2
        brow_t = 0.012 * (1.0 - 0.50 * _smoothstep(0.02, eye_span_x * 1.25, brow_x))
        brow_m = (
            _smoothstep(brow_t, brow_t * 0.35, np.abs(ly - brow_y))
            * _smoothstep(eye_span_x * 1.28, eye_span_x * 0.96, np.abs(brow_x))
        )
        skin = _blend_layer(skin, brow_rgb, brow_m * 0.94)

    # Glossy eye cornea vs satin-matte skin roughness
    r_size = 256
    ry, rx_g = np.mgrid[0:r_size, 0:r_size].astype(np.float32)
    ru = (rx_g + 0.5) / r_size
    rv = 1.0 - (ry + 0.5) / r_size
    rgh = np.full((r_size, r_size), 0.62, dtype=np.float32)
    for cx, sgn in ((0.5 - eye_offset_u, -1.0), (0.5 + eye_offset_u, 1.0)):
        lx = (ru - cx) * sgn
        ly = rv - eye_center_v + lx * 0.14
        em = _smoothstep(1.05, 0.78, np.sqrt((lx / eye_span_x) ** 2 + (ly / (eye_height * 0.92)) ** 2))
        rgh = rgh * (1.0 - em) + 0.14 * em

    _write_png_rgb_np(p_alb, np.clip(skin * 255.0 + 0.5, 0, 255).astype(np.uint8))
    _write_png_rgb_np(p_rgh, np.clip(np.stack((rgh, rgh, rgh), axis=-1) * 255.0 + 0.5, 0, 255).astype(np.uint8))
    _GENERATED_STEMS.add(stem)
    return p_alb, p_rgh


def ensure_miniature_texture_triplet(tex_dir: Path, stem: str) -> tuple[Path, Path, Path]:
    p_alb = tex_dir / f"{stem}_albedo.png"
    p_nrm = tex_dir / f"{stem}_normal.png"
    p_rgh = tex_dir / f"{stem}_roughness.png"
    if stem in _GENERATED_STEMS and p_alb.exists() and p_nrm.exists() and p_rgh.exists():
        return p_alb, p_nrm, p_rgh

    size = 256
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    u = (xx + 0.5) / size
    v = 1.0 - (yy + 0.5) / size

    if stem == "mini_cloth_painted":
        dab1 = _fbm_np(u, v, 5, 11, 301)
        dab2 = _fbm_np(u, v, 11, 6, 319)
        soft = _tile_noise_np(u, v, 24, 24, 347)
        h = np.clip(0.50 * dab1 + 0.34 * dab2 + 0.16 * soft, 0.0, 1.0)
        val = 0.88 + 0.18 * h
        alb = np.stack((val * 0.99, val * 1.00, val * 1.01), axis=-1)
        _GENERATED_STEMS.add(stem)
        return _emit_triplet_np(tex_dir, stem, alb, h, 0.78, 0.92, 0.22)

    if stem == "mini_leather_painted":
        stroke = _fbm_np(u, v, 4, 10, 401)
        sheen = _fbm_np(u, v, 8, 8, 419)
        fine = _tile_noise_np(u, v, 20, 20, 439)
        h = np.clip(0.45 * stroke + 0.40 * sheen + 0.15 * fine, 0.0, 1.0)
        val = 0.85 + 0.22 * h
        alb = np.stack((val * 1.02, val * 0.98, val * 0.94), axis=-1)
        _GENERATED_STEMS.add(stem)
        return _emit_triplet_np(tex_dir, stem, alb, h, 0.44, 0.64, 0.30)

    if stem == "mini_metal_painted":
        brush = _fbm_np(u, v, 3, 28, 501)
        grad = _fbm_np(u, v, 6, 6, 523)
        h = np.clip(0.62 * brush + 0.38 * grad, 0.0, 1.0)
        val = 0.88 + 0.18 * h
        alb = np.stack((val * 0.99, val * 1.00, val * 1.02), axis=-1)
        _GENERATED_STEMS.add(stem)
        return _emit_triplet_np(tex_dir, stem, alb, h, 0.22, 0.40, 0.22)

    if stem == "mini_rope_painted":
        twist = 0.5 + 0.5 * np.sin((u * 14.0 + v * 6.0) * math.tau)
        fiber = _fbm_np(u, v, 16, 4, 701)
        h = np.clip(0.65 * twist + 0.35 * fiber, 0.0, 1.0)
        val = 0.78 + 0.28 * h
        alb = np.stack((val * 1.03, val * 0.96, val * 0.82), axis=-1)
        _GENERATED_STEMS.add(stem)
        return _emit_triplet_np(tex_dir, stem, alb, h, 0.82, 0.95, 0.55)

    # mini_hair_painted
    strand1 = 0.5 + 0.5 * np.sin(u * math.tau * 10.0 + _tile_noise_np(u, v, 4, 4, 601) * 1.4)
    strand2 = 0.5 + 0.5 * np.sin(u * math.tau * 22.0 + 1.2)
    tip_grad = 0.84 + 0.22 * v
    h = np.clip(0.62 * strand1 + 0.26 * strand2 + 0.12 * _fbm_np(u, v, 6, 3, 617), 0.0, 1.0)
    val = (0.78 + 0.28 * h) * tip_grad
    alb = np.stack((val * 1.02, val * 0.96, val * 0.90), axis=-1)
    _GENERATED_STEMS.add(stem)
    return _emit_triplet_np(tex_dir, stem, alb, h, 0.46, 0.66, 0.28)


def ensure_miniature_trimmed_cloth(tex_dir: Path, stem: str, cloth_hex: str, trim_hex: str = "#E8B84E") -> tuple[Path, Path, Path]:
    """Pre-tinted painterly cloth with true antique-gold woven embroidery band + running stitch at v=0."""
    p_alb = tex_dir / f"{stem}_albedo.png"
    p_nrm = tex_dir / f"{stem}_normal.png"
    p_rgh = tex_dir / f"{stem}_roughness.png"
    if stem in _GENERATED_STEMS and p_alb.exists() and p_nrm.exists() and p_rgh.exists():
        return p_alb, p_nrm, p_rgh

    size = 256
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    u = (xx + 0.5) / size
    v = 1.0 - (yy + 0.5) / size

    dab1 = _fbm_np(u, v, 5, 11, 301)
    dab2 = _fbm_np(u, v, 11, 6, 319)
    soft = _tile_noise_np(u, v, 24, 24, 347)
    h = np.clip(0.50 * dab1 + 0.34 * dab2 + 0.16 * soft, 0.0, 1.0)
    val = 0.86 + 0.20 * h

    cs = cloth_hex.lstrip("#")
    c_rgb = np.array([int(cs[i:i+2], 16) / 255.0 for i in (0, 2, 4)], dtype=np.float32)
    ts = trim_hex.lstrip("#")
    t_rgb = np.array([int(ts[i:i+2], 16) / 255.0 for i in (0, 2, 4)], dtype=np.float32)

    alb = c_rgb[None, None, :] * val[..., None]

    dark_band = _smoothstep(0.012, 0.038, v) * (1.0 - _smoothstep(0.130, 0.155, v))
    alb = _blend_layer(alb, c_rgb * 0.40, dark_band * 0.72)

    gold_band = _smoothstep(0.042, 0.056, v) * (1.0 - _smoothstep(0.106, 0.120, v))
    pat_u = (u * 14.0) % 1.0 - 0.5
    pat_v = (v - 0.081) / 0.028
    diamond = 1.0 - _smoothstep(0.30, 0.44, np.abs(pat_u) * 1.55 + np.abs(pat_v))
    gm = gold_band[..., None]
    alb = alb * (1.0 - gm) + np.clip(t_rgb * (0.86 + 0.24 * diamond[..., None]), 0.0, 1.0) * gm

    stitch_v = _smoothstep(0.008, 0.002, np.abs(v - 0.146))
    stitch_u = _smoothstep(0.15, 0.30, np.sin(u * math.tau * 22.0))
    alb = _blend_layer(alb, np.clip(t_rgb * 1.05, 0.0, 1.0), stitch_v * stitch_u * 0.90)
    h = np.clip(h + gold_band * 0.26 + stitch_v * stitch_u * 0.14, 0.0, 1.0)

    _GENERATED_STEMS.add(stem)
    return _emit_triplet_np(tex_dir, stem, alb, h, 0.76, 0.90, 0.24)


def _load_packed_img(path: Path, colorspace: str) -> bpy.types.Image:
    img = bpy.data.images.load(str(path), check_existing=True)
    img.colorspace_settings.name = colorspace
    try:
        img.reload()
    except RuntimeError:
        pass
    try:
        img.pack()
    except RuntimeError:
        pass
    return img


def _wire_vertex_color_multiply(nodes, links, base_socket, target_socket) -> None:
    vcol = nodes.new("ShaderNodeVertexColor")
    vcol.layer_name = "Color"
    mix_vc = nodes.new("ShaderNodeMix")
    mix_vc.data_type = "RGBA"
    mix_vc.blend_type = "MULTIPLY"
    mix_vc.inputs["Factor"].default_value = 1.0
    links.new(base_socket, mix_vc.inputs["A"])
    links.new(vcol.outputs["Color"], mix_vc.inputs["B"])
    links.new(mix_vc.outputs["Result"], target_socket)


def make_miniature_material(
    name: str,
    tex_dir: Path,
    tex_stem: str,
    tint_hex: str = "#FFFFFF",
    metallic: float = 0.0,
    roughness_scale: float = 1.0,
    normal_strength: float = 0.24,
    uv_scale: float = 1.0,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    trim_hex: str | None = None,
) -> bpy.types.Material:
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    bsdf = nodes.get("Principled BSDF") or nodes.new("ShaderNodeBsdfPrincipled")

    if tex_stem.startswith("mini_face_"):
        p_alb, p_rgh = generate_heroic_face_map(tex_dir, stem=tex_stem)
        img_alb = nodes.new("ShaderNodeTexImage")
        img_alb.image = _load_packed_img(p_alb, "sRGB")
        img_alb.extension = "EXTEND"
        img_alb.interpolation = "Linear"

        img_rgh = nodes.new("ShaderNodeTexImage")
        img_rgh.image = _load_packed_img(p_rgh, "Non-Color")
        img_rgh.extension = "EXTEND"
        img_rgh.interpolation = "Linear"

        _wire_vertex_color_multiply(nodes, links, img_alb.outputs["Color"], bsdf.inputs["Base Color"])
        links.new(img_rgh.outputs["Color"], bsdf.inputs["Roughness"])
        bsdf.inputs["Metallic"].default_value = 0.0
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.34
        return mat

    if trim_hex is not None:
        p_alb, p_nrm, p_rgh = ensure_miniature_trimmed_cloth(tex_dir, tex_stem, cloth_hex=tint_hex, trim_hex=trim_hex)
        tint_hex = "#FFFFFF"
    else:
        p_alb, p_nrm, p_rgh = ensure_miniature_texture_triplet(tex_dir, tex_stem)

    tc = nodes.new("ShaderNodeTexCoord")
    mp = nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (uv_scale, uv_scale, uv_scale)
    links.new(tc.outputs["UV"], mp.inputs["Vector"])

    img_alb = nodes.new("ShaderNodeTexImage")
    img_alb.image = _load_packed_img(p_alb, "sRGB")
    img_alb.interpolation = "Linear"
    links.new(mp.outputs["Vector"], img_alb.inputs["Vector"])

    tint_mix = nodes.new("ShaderNodeMix")
    tint_mix.data_type = "RGBA"
    tint_mix.blend_type = "MULTIPLY"
    tint_mix.inputs["Factor"].default_value = 1.0
    tint_mix.inputs["B"].default_value = rgba(tint_hex, 1.0)
    links.new(img_alb.outputs["Color"], tint_mix.inputs["A"])

    _wire_vertex_color_multiply(nodes, links, tint_mix.outputs["Result"], bsdf.inputs["Base Color"])

    img_rgh = nodes.new("ShaderNodeTexImage")
    img_rgh.image = _load_packed_img(p_rgh, "Non-Color")
    img_rgh.interpolation = "Linear"
    links.new(mp.outputs["Vector"], img_rgh.inputs["Vector"])
    if abs(roughness_scale - 1.0) > 0.01:
        rm = nodes.new("ShaderNodeMath")
        rm.operation = "MULTIPLY"
        rm.use_clamp = True
        rm.inputs[1].default_value = roughness_scale
        links.new(img_rgh.outputs["Color"], rm.inputs[0])
        links.new(rm.outputs["Value"], bsdf.inputs["Roughness"])
    else:
        links.new(img_rgh.outputs["Color"], bsdf.inputs["Roughness"])

    if normal_strength > 0.01:
        img_nrm = nodes.new("ShaderNodeTexImage")
        img_nrm.image = _load_packed_img(p_nrm, "Non-Color")
        img_nrm.interpolation = "Linear"
        links.new(mp.outputs["Vector"], img_nrm.inputs["Vector"])
        nn = nodes.new("ShaderNodeNormalMap")
        nn.inputs["Strength"].default_value = normal_strength
        links.new(img_nrm.outputs["Color"], nn.inputs["Color"])
        links.new(nn.outputs["Normal"], bsdf.inputs["Normal"])

    bsdf.inputs["Metallic"].default_value = metallic
    if emission_hex and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = rgba(emission_hex, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def make_resin_grey_material(
    name: str = "mini_resin_grey",
    base_hex: str = "#747A84",
    roughness: float = 0.74,
    specular_ior: float = 0.25,
) -> bpy.types.Material:
    """Pure unpainted tabletop D&D grey-resin material with COLOR_0 crevice/edge shading."""
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    bsdf = nodes.get("Principled BSDF") or nodes.new("ShaderNodeBsdfPrincipled")

    rgb_node = nodes.new("ShaderNodeRGB")
    rgb_node.outputs["Color"].default_value = rgba(base_hex, 1.0)
    _wire_vertex_color_multiply(nodes, links, rgb_node.outputs["Color"], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = 0.0
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular_ior
    return mat


def make_flat_material(
    name: str,
    hex_color: str,
    roughness: float = 0.35,
    metallic: float = 0.0,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
) -> bpy.types.Material:
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    bsdf = nodes.get("Principled BSDF") or nodes.new("ShaderNodeBsdfPrincipled")

    rgb_node = nodes.new("ShaderNodeRGB")
    rgb_node.outputs["Color"].default_value = rgba(hex_color, 1.0)
    _wire_vertex_color_multiply(nodes, links, rgb_node.outputs["Color"], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if emission_hex and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = rgba(emission_hex, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


# ---------------------------------------------------------------------------
# UV & Paint Metadata Helpers
# ---------------------------------------------------------------------------

def assign_box_uvs(bm: bmesh.types.BMesh, uv_scale: float = 1.8) -> None:
    uv_layer = bm.loops.layers.uv.get("UVMap") or bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for lp in f.loops:
            co = lp.vert.co
            if az >= ax and az >= ay:
                u, v = co.x, co.y
            elif ax >= ay:
                u, v = co.y, co.z
            else:
                u, v = co.x, co.z
            lp[uv_layer].uv = (u * uv_scale, v * uv_scale)


def assign_front_face_uvs(bm: bmesh.types.BMesh, center: Sequence[float], width: float, height: float) -> None:
    uv_layer = bm.loops.layers.uv.get("UVMap") or bm.loops.layers.uv.new("UVMap")
    cx, cy, cz = center
    for f in bm.faces:
        for lp in f.loops:
            p = lp.vert.co
            dx = (p.x - cx) / max(0.01, width)
            dz = (p.z - cz) / max(0.01, height)
            u = 0.5 + dx * 0.50
            v = 0.49 + dz * 0.49
            if p.y > cy + width * 0.16:
                u = 0.06 if p.x < cx else 0.94
                v = 0.78
            lp[uv_layer].uv = (max(0.01, min(0.99, u)), max(0.01, min(0.99, v)))


def _set_corner_color_layer(mesh: bpy.types.Mesh, name: str, corner_rgba: np.ndarray) -> None:
    attr = mesh.color_attributes.get(name)
    if attr is None or attr.domain != "CORNER":
        if attr is not None:
            mesh.color_attributes.remove(attr)
        attr = mesh.color_attributes.new(name=name, type="BYTE_COLOR", domain="CORNER")
    attr.data.foreach_set("color", corner_rgba.astype(np.float32).ravel())


def _tag_paint_meta(
    obj: bpy.types.Object,
    edge_hl: float = 0.18,
    wash_str: float = 0.36,
    zenith_hi: float = 1.00,
    zenith_lo: float = 0.58,
    skip_edge_hl: bool = False,
) -> None:
    obj["mini_edge_hl"] = float(edge_hl)
    obj["mini_wash_str"] = float(wash_str)
    obj["mini_zenith_hi"] = float(zenith_hi)
    obj["mini_zenith_lo"] = float(zenith_lo)
    obj["mini_skip_edge_hl"] = bool(skip_edge_hl)


def _finalize_mesh_obj(
    name: str,
    mesh: bpy.types.Mesh,
    material: bpy.types.Material,
    parent: bpy.types.Object | None,
    smooth: bool,
    edge_hl: float,
    wash_str: float,
    zenith_hi: float,
    zenith_lo: float,
    skip_edge_hl: bool,
) -> bpy.types.Object:
    mesh.name = name
    if mesh.uv_layers:
        mesh.uv_layers[0].name = "UVMap"
        mesh.uv_layers[0].active = True
        mesh.uv_layers[0].active_render = True
    if not mesh.materials:
        mesh.materials.append(material)
    if smooth:
        for poly in mesh.polygons:
            poly.use_smooth = True
    n_loops = len(mesh.loops)
    if n_loops > 0:
        _set_corner_color_layer(mesh, "Color", np.ones((n_loops, 4), dtype=np.float32))
    obj = bpy.data.objects.new(name, mesh)
    _tag_paint_meta(obj, edge_hl, wash_str, zenith_hi, zenith_lo, skip_edge_hl)
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    return obj


# ---------------------------------------------------------------------------
# Stage 1: Voxel-Remesh Organic Anatomy Sculpting
# ---------------------------------------------------------------------------

def voxel_sculpt_part(
    name: str,
    bm: bmesh.types.BMesh,
    material: bpy.types.Material,
    parent: bpy.types.Object | None = None,
    voxel_size: float = 0.011,
    smooth_iters: int = 6,
    smooth_factor: float = 0.55,
    decimate_ratio: float = 0.45,
    uv_scale: float = 2.0,
    custom_uv_fn: Callable[[bmesh.types.BMesh], None] | None = None,
    smooth: bool = True,
    edge_hl: float = 0.16,
    wash_str: float = 0.36,
    zenith_hi: float = 1.00,
    zenith_lo: float = 0.58,
    skip_edge_hl: bool = False,
) -> bpy.types.Object:
    """Fuse overlapping bmesh anatomy volumes into one organic manifold mesh via Voxel Remesh."""
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    ctrl_mesh = bpy.data.meshes.new(f"{name}_ctrl")
    bm.to_mesh(ctrl_mesh)
    bm.free()

    tmp_obj = bpy.data.objects.new(f"{name}_tmp", ctrl_mesh)
    tmp_obj.data.materials.append(material)
    bpy.context.scene.collection.objects.link(tmp_obj)

    rm = tmp_obj.modifiers.new("VoxelRemesh", "REMESH")
    rm.mode = "VOXEL"
    rm.voxel_size = voxel_size
    rm.adaptivity = 0.0
    rm.use_smooth_shade = True

    if smooth_iters > 0:
        sm = tmp_obj.modifiers.new("Smooth", "SMOOTH")
        sm.factor = smooth_factor
        sm.iterations = smooth_iters

    if 0.05 < decimate_ratio < 0.99:
        dec = tmp_obj.modifiers.new("Decimate", "DECIMATE")
        dec.ratio = decimate_ratio

    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = tmp_obj.evaluated_get(depsgraph)
    baked_mesh = bpy.data.meshes.new_from_object(eval_obj, preserve_all_data_layers=True, depsgraph=depsgraph)
    bpy.data.objects.remove(tmp_obj, do_unlink=True)
    bpy.data.meshes.remove(ctrl_mesh, do_unlink=True)

    # Always assign UVs AFTER voxel remesh (REMESH strips prior UV layers!)
    bm_post = bmesh.new()
    bm_post.from_mesh(baked_mesh)
    bmesh.ops.recalc_face_normals(bm_post, faces=bm_post.faces)
    if custom_uv_fn is not None:
        custom_uv_fn(bm_post)
    else:
        assign_box_uvs(bm_post, uv_scale=uv_scale)
    bm_post.to_mesh(baked_mesh)
    bm_post.free()

    return _finalize_mesh_obj(name, baked_mesh, material, parent, smooth, edge_hl, wash_str, zenith_hi, zenith_lo, skip_edge_hl)


def build_heroic_miniature_head(
    name: str,
    material: bpy.types.Material,
    parent: bpy.types.Object | None = None,
    center: Sequence[float] = (0.0, 0.0, 0.165),
    scale: float = 1.0,
    voxel_size: float = 0.0068,
    decimate_ratio: float = 0.52,
) -> bpy.types.Object:
    """Sculpt a heroic ~4.8-head tabletop miniature head with real facial planes via Voxel Remesh."""
    cx, cy, cz = center
    s = scale
    bm = bmesh.new()

    def ell(off: Sequence[float], rad: Sequence[float], rot_x: float = 0.0, rot_y: float = 0.0) -> None:
        rot = Matrix.Rotation(math.radians(rot_y), 4, "Y") @ Matrix.Rotation(math.radians(rot_x), 4, "X")
        xf = Matrix.Translation((cx + off[0] * s, cy + off[1] * s, cz + off[2] * s)) @ rot @ Matrix.Diagonal((rad[0] * s, rad[1] * s, rad[2] * s, 1.0))
        bmesh.ops.create_uvsphere(bm, u_segments=14, v_segments=10, radius=1.0, matrix=xf)

    # Cranium vault & occiput
    ell((0.0, 0.015, 0.042), (0.128, 0.138, 0.136))
    # Upper brow ridge & forehead plane
    ell((0.0, -0.068, 0.056), (0.104, 0.066, 0.064), rot_x=-10)
    # Sculpted cheekbones / zygomatic arches
    for sx in (-1.0, 1.0):
        ell((sx * 0.072, -0.072, -0.014), (0.052, 0.052, 0.046), rot_y=sx * 16)
        # Subtle eye-brow outer flare
        ell((sx * 0.054, -0.102, 0.036), (0.036, 0.022, 0.018), rot_y=sx * -12)
        # Tapered mandibular jawline
        ell((sx * 0.050, -0.042, -0.078), (0.046, 0.068, 0.044), rot_x=24, rot_y=sx * -18)
        # Tucked stylized ears
        ell((sx * 0.126, 0.014, -0.008), (0.022, 0.032, 0.048), rot_y=sx * 14)
    # Lower face & distinct agile pointed chin
    ell((0.0, -0.064, -0.074), (0.072, 0.068, 0.064), rot_x=14)
    ell((0.0, -0.098, -0.118), (0.036, 0.038, 0.032), rot_x=10)
    # Real sculpted nasal bridge & rounded tip
    ell((0.0, -0.126, -0.002), (0.018, 0.028, 0.038), rot_x=-20)
    ell((0.0, -0.146, -0.030), (0.020, 0.022, 0.018))

    def _uv(bm_post: bmesh.types.BMesh) -> None:
        assign_front_face_uvs(bm_post, (cx, cy, cz - 0.008 * s), width=0.135 * s, height=0.148 * s)

    return voxel_sculpt_part(
        name=name,
        bm=bm,
        material=material,
        parent=parent,
        voxel_size=voxel_size * s,
        smooth_iters=4,
        smooth_factor=0.52,
        decimate_ratio=decimate_ratio,
        custom_uv_fn=_uv,
        edge_hl=0.05,
        wash_str=0.30,
        zenith_hi=1.00,
        zenith_lo=0.72,
        skip_edge_hl=True,
    )


# ---------------------------------------------------------------------------
# Stage 2: Real Headless Cloth Simulation over Manifold Voxel Mannequin
# ---------------------------------------------------------------------------

def build_collision_proxy(mesh_objs: Sequence[bpy.types.Object], voxel_size: float = 0.022) -> bpy.types.Object:
    """Create a temporary watertight COLLISION mannequin in world space for headless cloth baking."""
    bpy.context.view_layer.update()
    bm = bmesh.new()
    for obj in mesh_objs:
        if obj is None or obj.type != "MESH" or obj.data is None:
            continue
        mw = obj.matrix_world
        tmp = bmesh.new()
        tmp.from_mesh(obj.data)
        vmap = [bm.verts.new(mw @ v.co) for v in tmp.verts]
        for f in tmp.faces:
            try:
                bm.faces.new([vmap[v.index] for v in f.verts])
            except ValueError:
                pass
        tmp.free()

    mesh = bpy.data.meshes.new("_MiniColProxyMesh")
    bm.to_mesh(mesh)
    bm.free()

    proxy = bpy.data.objects.new("_MiniColProxy", mesh)
    bpy.context.scene.collection.objects.link(proxy)

    if voxel_size > 0.0:
        rm = proxy.modifiers.new("Voxel", "REMESH")
        rm.mode = "VOXEL"
        rm.voxel_size = voxel_size
        dg = bpy.context.evaluated_depsgraph_get()
        baked = bpy.data.meshes.new_from_object(proxy.evaluated_get(dg), depsgraph=dg)
        proxy.modifiers.remove(rm)
        old_m = proxy.data
        proxy.data = baked
        bpy.data.meshes.remove(old_m)

    col = proxy.modifiers.new("Collision", "COLLISION")
    col.settings.thickness_outer = 0.012
    col.settings.damping = 0.45
    return proxy


def simulate_and_bake_cloth(
    name: str,
    bm_cloth: bmesh.types.BMesh,
    pin_pred: Callable[[Vector], bool],
    collision_obj: bpy.types.Object | None,
    material: bpy.types.Material,
    parent: bpy.types.Object | None = None,
    frames: int = 24,
    wind_strength: float = 45.0,
    wind_dir: Sequence[float] = (0.35, 0.92, 0.14),
    mass: float = 0.34,
    stiffness: float = 14.0,
    bending: float = 0.65,
    distance_min: float = 0.014,
    solidify_thickness: float = 0.014,
    subsurf_levels: int = 1,
    edge_hl: float = 0.20,
    wash_str: float = 0.40,
    zenith_hi: float = 1.00,
    zenith_lo: float = 0.56,
) -> bpy.types.Object:
    """Run real Blender CLOTH + COLLISION + WIND physics headlessly via frame_set() and bake static mesh."""
    bmesh.ops.recalc_face_normals(bm_cloth, faces=bm_cloth.faces)
    if not bm_cloth.loops.layers.uv:
        assign_box_uvs(bm_cloth, uv_scale=1.6)

    src_mesh = bpy.data.meshes.new(f"{name}_sim_mesh")
    bm_cloth.to_mesh(src_mesh)
    bm_cloth.free()

    sim_obj = bpy.data.objects.new(f"{name}_sim", src_mesh)
    sim_obj.data.materials.append(material)
    bpy.context.scene.collection.objects.link(sim_obj)

    vg = sim_obj.vertex_groups.new(name="Pin")
    for v in src_mesh.vertices:
        if pin_pred(v.co):
            vg.add([v.index], 1.0, "REPLACE")

    cm = sim_obj.modifiers.new("Cloth", "CLOTH")
    cm.settings.vertex_group_mass = "Pin"
    cm.settings.mass = mass
    cm.settings.quality = 5
    cm.settings.tension_stiffness = stiffness
    cm.settings.compression_stiffness = stiffness
    cm.settings.shear_stiffness = stiffness * 0.55
    cm.settings.bending_stiffness = bending
    cm.settings.air_damping = 1.4
    cm.collision_settings.use_collision = collision_obj is not None
    cm.collision_settings.collision_quality = 4
    cm.collision_settings.distance_min = distance_min
    cm.collision_settings.use_self_collision = False
    cm.point_cache.frame_start = 1
    cm.point_cache.frame_end = frames

    wind_obj = None
    if wind_strength > 0.01:
        wd = Vector(wind_dir).normalized()
        w_rot = wd.to_track_quat("Z", "Y").to_euler()
        bpy.ops.object.effector_add(type="WIND", location=(0.0, -1.2, 1.0), rotation=w_rot)
        wind_obj = bpy.context.active_object
        wind_obj.field.strength = wind_strength
        wind_obj.field.flow = 0.5

    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = frames
    for f in range(1, frames + 1):
        scene.frame_set(f)

    # Capture draped geometry
    dg = bpy.context.evaluated_depsgraph_get()
    draped_mesh = bpy.data.meshes.new_from_object(sim_obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)

    # Clean up simulation helper objects before solidification
    bpy.data.objects.remove(sim_obj, do_unlink=True)
    bpy.data.meshes.remove(src_mesh, do_unlink=True)
    if wind_obj is not None:
        bpy.data.objects.remove(wind_obj, do_unlink=True)
    scene.frame_set(1)

    # Transform world-space draped vertices into parent's local space
    if parent is not None:
        bpy.context.view_layer.update()
        inv_mw = parent.matrix_world.inverted_safe()
        for v in draped_mesh.vertices:
            v.co = inv_mw @ v.co

    # Solidify + Subsurf for crisp miniature resin cloth thickness & smooth folds
    post_obj = bpy.data.objects.new(f"{name}_post", draped_mesh)
    post_obj.data.materials.append(material)
    scene.collection.objects.link(post_obj)

    if solidify_thickness > 0.0:
        sol = post_obj.modifiers.new("Solidify", "SOLIDIFY")
        sol.thickness = solidify_thickness
        sol.offset = 0.0

    if subsurf_levels > 0:
        sub = post_obj.modifiers.new("Subsurf", "SUBSURF")
        sub.levels = subsurf_levels
        sub.render_levels = subsurf_levels

    dg2 = bpy.context.evaluated_depsgraph_get()
    final_mesh = bpy.data.meshes.new_from_object(post_obj.evaluated_get(dg2), preserve_all_data_layers=True, depsgraph=dg2)
    bpy.data.objects.remove(post_obj, do_unlink=True)
    bpy.data.meshes.remove(draped_mesh, do_unlink=True)

    return _finalize_mesh_obj(name, final_mesh, material, parent, True, edge_hl, wash_str, zenith_hi, zenith_lo, False)


# ---------------------------------------------------------------------------
# Stage 3: Shrinkwrap Conformal Gear & Armor Fitting
# ---------------------------------------------------------------------------

def shrinkwrap_gear_part(
    name: str,
    bm: bmesh.types.BMesh,
    target_obj: bpy.types.Object,
    material: bpy.types.Material,
    parent: bpy.types.Object | None = None,
    offset: float = 0.008,
    solidify_thickness: float = 0.015,
    bevel_width: float = 0.0025,
    subsurf_levels: int = 1,
    uv_scale: float = 2.4,
    edge_hl: float = 0.24,
    wash_str: float = 0.38,
    zenith_hi: float = 1.00,
    zenith_lo: float = 0.56,
) -> bpy.types.Object:
    """Conform straps, belts, baldrics, pauldrons & cuffs tightly onto target_obj via SHRINKWRAP."""
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    if not bm.loops.layers.uv:
        assign_box_uvs(bm, uv_scale=uv_scale)

    ctrl = bpy.data.meshes.new(f"{name}_ctrl")
    bm.to_mesh(ctrl)
    bm.free()

    tmp = bpy.data.objects.new(f"{name}_tmp", ctrl)
    tmp.data.materials.append(material)
    bpy.context.scene.collection.objects.link(tmp)

    sw = tmp.modifiers.new("Shrinkwrap", "SHRINKWRAP")
    sw.target = target_obj
    sw.wrap_method = "NEAREST_SURFACEPOINT"
    sw.wrap_mode = "OUTSIDE_SURFACE"
    sw.offset = offset

    if solidify_thickness > 0.0:
        sol = tmp.modifiers.new("Solidify", "SOLIDIFY")
        sol.thickness = solidify_thickness
        sol.offset = 1.0

    if bevel_width > 0.0:
        bv = tmp.modifiers.new("Bevel", "BEVEL")
        bv.width = bevel_width
        bv.segments = 2
        bv.limit_method = "ANGLE"
        bv.angle_limit = math.radians(32.0)

    if subsurf_levels > 0:
        sub = tmp.modifiers.new("Subsurf", "SUBSURF")
        sub.levels = subsurf_levels
        sub.render_levels = subsurf_levels

    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    baked = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    bpy.data.objects.remove(tmp, do_unlink=True)
    bpy.data.meshes.remove(ctrl, do_unlink=True)

    if parent is not None:
        inv_mw = parent.matrix_world.inverted_safe()
        for v in baked.vertices:
            v.co = inv_mw @ v.co

    return _finalize_mesh_obj(name, baked, material, parent, True, edge_hl, wash_str, zenith_hi, zenith_lo, False)


def finish_hard_surface_part(
    name: str,
    bm: bmesh.types.BMesh,
    material: bpy.types.Material,
    parent: bpy.types.Object | None = None,
    subsurf_levels: int = 0,
    solidify_thickness: float = 0.0,
    bevel_width: float = 0.0,
    smooth: bool = True,
    uv_scale: float = 2.4,
    edge_hl: float = 0.24,
    wash_str: float = 0.34,
    zenith_hi: float = 1.00,
    zenith_lo: float = 0.58,
    skip_edge_hl: bool = False,
) -> bpy.types.Object:
    """Standard modifier-baked hard-surface / prop part (weapons, buckles, vials, rings, hair locks)."""
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    if not bm.loops.layers.uv:
        assign_box_uvs(bm, uv_scale=uv_scale)

    ctrl = bpy.data.meshes.new(f"{name}_ctrl")
    bm.to_mesh(ctrl)
    bm.free()

    tmp = bpy.data.objects.new(f"{name}_tmp", ctrl)
    tmp.data.materials.append(material)
    bpy.context.scene.collection.objects.link(tmp)

    if bevel_width > 0.0:
        bv = tmp.modifiers.new("Bevel", "BEVEL")
        bv.width = bevel_width
        bv.segments = 2
        bv.limit_method = "ANGLE"
        bv.angle_limit = math.radians(32.0)

    if solidify_thickness > 0.0:
        sol = tmp.modifiers.new("Solidify", "SOLIDIFY")
        sol.thickness = solidify_thickness
        sol.offset = 0.0

    if subsurf_levels > 0:
        sub = tmp.modifiers.new("Subsurf", "SUBSURF")
        sub.levels = subsurf_levels
        sub.render_levels = subsurf_levels

    dg = bpy.context.evaluated_depsgraph_get()
    baked = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    bpy.data.objects.remove(tmp, do_unlink=True)
    bpy.data.meshes.remove(ctrl, do_unlink=True)

    return _finalize_mesh_obj(name, baked, material, parent, smooth, edge_hl, wash_str, zenith_hi, zenith_lo, skip_edge_hl)


# ---------------------------------------------------------------------------
# Stage 4: Whole-Character BVHTree Oil-Wash AO + 'Eavy Metal Edge Highlight Bake
# ---------------------------------------------------------------------------

def _fibonacci_hemisphere_dirs(count: int = 32) -> list[Vector]:
    dirs: list[Vector] = []
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(count):
        z = (i + 0.5) / count
        r = math.sqrt(max(0.0, 1.0 - z * z))
        theta = golden * i
        dirs.append(Vector((math.cos(theta) * r, math.sin(theta) * r, z)).normalized())
    return dirs


def bake_miniature_paint_job(
    root_objs: Sequence[bpy.types.Object],
    ray_count: int = 32,
    max_ao_dist: float = 0.26,
    monochrome_wash: bool = False,
) -> None:
    """Bake true whole-character BVHTree raycast oil-wash AO + convex edge highlights to COLOR_0."""
    bpy.context.view_layer.update()
    all_objs = [o for o in collect_hierarchy(root_objs) if o.type == "MESH" and o.data is not None]
    if not all_objs:
        return

    combined_bm = bmesh.new()
    z_min, z_max = 1e9, -1e9
    for obj in all_objs:
        mw = obj.matrix_world
        tmp = bmesh.new()
        tmp.from_mesh(obj.data)
        vmap = []
        for v in tmp.verts:
            wv = mw @ v.co
            vmap.append(combined_bm.verts.new(wv))
            if wv.z < z_min:
                z_min = wv.z
            if wv.z > z_max:
                z_max = wv.z
        for f in tmp.faces:
            try:
                combined_bm.faces.new([vmap[v.index] for v in f.verts])
            except ValueError:
                pass
        tmp.free()

    bvh = BVHTree.FromBMesh(combined_bm, epsilon=1e-5)
    combined_bm.free()

    height_span = max(0.25, z_max - z_min)
    local_dirs = _fibonacci_hemisphere_dirs(ray_count)

    for obj in all_objs:
        mesh = obj.data
        mw = obj.matrix_world
        mw_n = mw.to_3x3().inverted_safe().transposed()

        edge_hl = float(obj.get("mini_edge_hl", 0.18))
        wash_str = float(obj.get("mini_wash_str", 0.36))
        zen_hi = float(obj.get("mini_zenith_hi", 1.00))
        zen_lo = float(obj.get("mini_zenith_lo", 0.58))
        skip_edge = bool(obj.get("mini_skip_edge_hl", False))

        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table()
        bm.normal_update()

        vert_col = np.ones((len(bm.verts), 4), dtype=np.float32)

        for v in bm.verts:
            vw = mw @ v.co
            nw = mw_n @ v.normal
            if nw.length > 1e-5:
                nw.normalize()
            else:
                nw = Vector((0.0, 0.0, 1.0))

            ref = Vector((1.0, 0.0, 0.0)) if abs(nw.x) < 0.8 else Vector((0.0, 1.0, 0.0))
            tan = ref.cross(nw).normalized()
            bit = nw.cross(tan).normalized()

            origin = vw + nw * 0.004
            occluded = 0.0
            for ld in local_dirs:
                rd = tan * ld.x + bit * ld.y + nw * ld.z
                hit, _hn, _idx, dist = bvh.ray_cast(origin, rd, max_ao_dist)
                if hit is not None and dist is not None:
                    w = 1.0 - (dist / max_ao_dist)
                    occluded += w * w

            ao = max(0.0, min(1.0, 1.0 - (occluded / ray_count) * 2.25 * (wash_str / 0.36)))

            curv = 0.0
            if v.link_edges:
                s = 0.0
                for e in v.link_edges:
                    ov = e.other_vert(v)
                    d = ov.co - v.co
                    dl = d.length
                    if dl > 1e-5:
                        s += (d / dl).dot(v.normal)
                curv = -s / len(v.link_edges)

            ridge = 0.0 if skip_edge else max(0.0, min(0.80, (curv - 0.080) * 2.1))
            crease = max(0.0, min(1.0, (-curv - 0.035) * 2.6))

            ht = max(0.0, min(1.0, (vw.z - z_min) / height_span))
            zen = (0.5 + 0.5 * nw.z) * 0.62 + ht * 0.38
            zen_val = zen_lo + (zen_hi - zen_lo) * zen

            val = zen_val * (0.60 + 0.40 * ao) * (1.0 - crease * wash_str * 0.70)
            val += ridge * edge_hl * (0.30 + 0.70 * ao)

            if monochrome_wash:
                r = g = b = val
                vert_col[v.index] = (
                    max(0.30, min(0.92, r)),
                    max(0.30, min(0.92, g)),
                    max(0.30, min(0.92, b)),
                    1.0,
                )
            else:
                shadow_amt = max(0.0, min(1.0, 1.0 - ao * 0.74 - zen * 0.26))
                r = val * (1.02 + 0.05 * ridge - 0.09 * shadow_amt)
                g = val * (1.00 + 0.02 * ridge - 0.06 * shadow_amt)
                b = val * (0.98 - 0.02 * ridge + 0.10 * shadow_amt)
                vert_col[v.index] = (
                    max(0.28, min(1.0, r)),
                    max(0.26, min(1.0, g)),
                    max(0.32, min(1.0, b)),
                    1.0,
                )

        bm.free()

        n_loops = len(mesh.loops)
        loop_vi = np.empty(n_loops, dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", loop_vi)
        _set_corner_color_layer(mesh, "Color", vert_col[loop_vi])


# ---------------------------------------------------------------------------
# D&D Unpainted Grey-Resin Sculpting Primitives (Sharp Contours & Micro-Detail)
# ---------------------------------------------------------------------------

def _add_tube_segment(bm: bmesh.types.BMesh, p0: Sequence[float], p1: Sequence[float], r: float, segs: int = 8) -> None:
    v0 = Vector(p0)
    v1 = Vector(p1)
    d = v1 - v0
    length = max(1e-5, d.length)
    z_axis = d / length
    ref = Vector((1.0, 0.0, 0.0)) if abs(z_axis.x) < 0.85 else Vector((0.0, 1.0, 0.0))
    x_axis = ref.cross(z_axis).normalized()
    y_axis = z_axis.cross(x_axis).normalized()
    xf = Matrix.Translation((v0 + v1) * 0.5)
    m = Matrix.Identity(4)
    m[0][0], m[1][0], m[2][0] = x_axis.x, x_axis.y, x_axis.z
    m[0][1], m[1][1], m[2][1] = y_axis.x, y_axis.y, y_axis.z
    m[0][2], m[1][2], m[2][2] = z_axis.x, z_axis.y, z_axis.z
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r, radius2=r, depth=length, matrix=xf @ m)


def add_hollow_buckle(
    bm: bmesh.types.BMesh,
    center: Sequence[float],
    width: float = 0.072,
    height: float = 0.056,
    depth: float = 0.016,
    bar_w: float = 0.010,
    rot_deg: Sequence[float] = (0.0, 0.0, 0.0),
) -> None:
    """Build a real 4-bar open rectangular tabletop buckle with center crossbar & angled prong."""
    rx, ry, rz = [math.radians(a) for a in rot_deg]
    xf = Matrix.Translation(Vector(center)) @ Matrix.Rotation(rz, 4, "Z") @ Matrix.Rotation(ry, 4, "Y") @ Matrix.Rotation(rx, 4, "X")

    def _bar(off, sz):
        m = xf @ Matrix.Translation(Vector(off)) @ Matrix.Diagonal((sz[0], sz[1], sz[2], 1.0))
        ret = bmesh.ops.create_cube(bm, size=1.0, matrix=m)
        edges = list({e for v in ret["verts"] for e in v.link_edges})
        bmesh.ops.bevel(bm, geom=edges, offset=min(bar_w * 0.22, 0.002), segments=1, affect="EDGES", clamp_overlap=True)

    _bar((0.0, 0.0, height * 0.5 - bar_w * 0.5), (width, depth, bar_w))
    _bar((0.0, 0.0, -height * 0.5 + bar_w * 0.5), (width, depth, bar_w))
    _bar((-width * 0.5 + bar_w * 0.5, 0.0, 0.0), (bar_w, depth, height - bar_w))
    _bar((width * 0.5 - bar_w * 0.5, 0.0, 0.0), (bar_w, depth, height - bar_w))
    _bar((0.0, 0.0, 0.0), (bar_w * 0.72, depth * 0.85, height - bar_w))
    _bar((width * 0.22, -depth * 0.32, 0.0), (width * 0.48, depth * 0.45, bar_w * 0.60))


def build_sculpted_dnd_head(
    name: str,
    material: bpy.types.Material,
    parent: bpy.types.Object | None = None,
    center: Sequence[float] = (0.0, -0.008, 0.165),
    scale: float = 1.0,
    voxel_size: float = 0.0062,
    decimate_ratio: float = 0.46,
) -> tuple[bpy.types.Object, list[bpy.types.Object]]:
    """Sculpt a planar, expressive D&D miniature head with REAL 3D eyelids, furrowed brow & carved pupils."""
    cx, cy, cz = center
    s = scale
    bm = bmesh.new()

    def ell(off, rad, rot_x=0.0, rot_y=0.0, segs=14, rings=10):
        rot = Matrix.Rotation(math.radians(rot_y), 4, "Y") @ Matrix.Rotation(math.radians(rot_x), 4, "X")
        xf = Matrix.Translation((cx + off[0] * s, cy + off[1] * s, cz + off[2] * s)) @ rot @ Matrix.Diagonal((rad[0] * s, rad[1] * s, rad[2] * s, 1.0))
        bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=rings, radius=1.0, matrix=xf)

    ell((0.0, 0.016, 0.044), (0.118, 0.130, 0.128))
    ell((0.0, -0.068, 0.062), (0.098, 0.060, 0.056), rot_x=-14)
    for sx in (-1.0, 1.0):
        ell((sx * 0.044, -0.114, 0.036), (0.042, 0.022, 0.017), rot_x=-8, rot_y=sx * -18)
        ell((sx * 0.068, -0.078, -0.024), (0.048, 0.046, 0.038), rot_y=sx * 20)
        ell((sx * 0.046, -0.044, -0.078), (0.042, 0.066, 0.040), rot_x=26, rot_y=sx * -22)
        ell((sx * 0.118, 0.014, -0.008), (0.020, 0.028, 0.044), rot_y=sx * 16)
    ell((0.0, -0.064, -0.074), (0.066, 0.064, 0.058), rot_x=16)
    ell((0.0, -0.096, -0.116), (0.032, 0.034, 0.028), rot_x=12)
    ell((0.0, -0.128, 0.002), (0.015, 0.028, 0.040), rot_x=-22)
    ell((0.0, -0.150, -0.028), (0.018, 0.020, 0.016))
    for sx in (-1.0, 1.0):
        ell((sx * 0.017, -0.136, -0.032), (0.010, 0.012, 0.010))

    head_obj = voxel_sculpt_part(
        name=name, bm=bm, material=material, parent=parent,
        voxel_size=voxel_size * s, smooth_iters=2, smooth_factor=0.35, decimate_ratio=decimate_ratio,
        uv_scale=2.4, edge_hl=0.08, wash_str=0.42, zenith_hi=1.00, zenith_lo=0.58,
    )

    bm_eyes = bmesh.new()
    for sx in (-1.0, 1.0):
        ex, ey, ez = cx + sx * 0.044 * s, cy - 0.106 * s, cz + 0.006 * s
        r_eye = 0.026 * s
        ret = bmesh.ops.create_uvsphere(bm_eyes, u_segments=14, v_segments=10, radius=r_eye, matrix=Matrix.Translation((ex, ey, ez)))
        for v in ret["verts"]:
            dx = (v.co.x - ex) / r_eye
            dz = (v.co.z - ez) / r_eye
            if v.co.y < ey - r_eye * 0.35:
                d_iris = math.sqrt(dx * dx + dz * dz)
                if d_iris < 0.30:
                    v.co.y += 0.0085 * s
                elif d_iris < 0.56:
                    v.co.y += 0.0038 * s

        # Continuous smooth hooded upper eyelid (angled downward inward for intense rogue focus!)
        lid_sections = []
        for k in range(7):
            t = (k / 6.0) - 0.5
            ang = t * 1.65
            lx = ex + math.sin(ang) * (r_eye * 1.15)
            ly = ey - math.cos(ang) * (r_eye * 1.02)
            lz = ez + math.cos(ang * 0.9) * (r_eye * 0.68) + (t * sx) * (0.011 * s)
            rad = (0.0068 - abs(t) * 0.0032) * s
            lid_sections.append(((lx, ly, lz), rad, rad, 0, 90))
        add_anatomical_loft(bm_eyes, lid_sections, segs=8)

        # Continuous smooth lower eyelid ridge
        low_sections = []
        for k in range(6):
            t = (k / 5.0) - 0.5
            ang = t * 1.55
            lx = ex + math.sin(ang) * (r_eye * 1.10)
            ly = ey - math.cos(ang) * (r_eye * 0.98)
            lz = ez - math.cos(ang * 0.85) * (r_eye * 0.54) + (t * sx) * (0.004 * s)
            rad = (0.0052 - abs(t) * 0.0022) * s
            low_sections.append(((lx, ly, lz), rad, rad, 0, 90))
        add_anatomical_loft(bm_eyes, low_sections, segs=8)

        # Continuous sculpted furrowed eyebrow arch
        brow_sections = [
            ((ex - sx * 0.028 * s, ey - 0.026 * s, ez + 0.028 * s), 0.0078 * s, 0.0068 * s, 0, 90),
            ((ex - sx * 0.004 * s, ey - 0.032 * s, ez + 0.042 * s), 0.0072 * s, 0.0062 * s, 0, 90),
            ((ex + sx * 0.024 * s, ey - 0.024 * s, ez + 0.045 * s), 0.0060 * s, 0.0052 * s, 0, 90),
            ((ex + sx * 0.044 * s, ey - 0.010 * s, ez + 0.034 * s), 0.0038 * s, 0.0035 * s, 0, 90),
        ]
        add_anatomical_loft(bm_eyes, brow_sections, segs=8)

    eye_obj = finish_hard_surface_part(
        f"{name}_Eyes", bm_eyes, material, parent=parent,
        subsurf_levels=1, edge_hl=0.10, wash_str=0.46, zenith_hi=1.00, zenith_lo=0.52,
    )
    return head_obj, [eye_obj]


def build_sculpted_dnd_hood(
    name: str,
    material: bpy.types.Material,
    parent: bpy.types.Object | None = None,
    center: Sequence[float] = (0.0, -0.008, 0.165),
    scale: float = 1.0,
) -> bpy.types.Object:
    """Closed continuous medieval rogue hood with peaked brow overhang, deep radial folds & drooping tail."""
    cx, cy, cz = center
    s = scale
    bm = bmesh.new()

    n_rings = 14
    n_segs = 28
    rings = []
    for ri in range(n_rings):
        t = ri / (n_rings - 1)
        rc_y = cy + (-0.118 + t * 0.485) * s
        rc_z = cz + (0.012 + math.sin(t * math.pi * 0.85) * 0.055 - (t ** 2.2) * 0.125) * s
        rx = (0.148 + math.sin(t * math.pi) * 0.056) * ((1.0 - t * 0.90) ** 0.75) * s
        rz = (0.158 + math.sin(t * math.pi) * 0.052) * ((1.0 - t * 0.90) ** 0.78) * s
        rx = max(0.010 * s, rx)
        rz = max(0.012 * s, rz)

        rv = []
        for si in range(n_segs):
            ang = (si / n_segs) * math.tau
            fold_env = math.sin(t * math.pi) ** 0.75
            ridge = math.sin(ang * 7.0 + t * 3.8) * 0.014 * fold_env * s
            crease = -abs(math.sin(ang * 3.5 - t * 2.2)) * 0.010 * fold_env * s
            rr = ridge + crease

            px = cx + math.sin(ang) * (rx + rr)
            pz = rc_z + math.cos(ang) * (rz + rr)
            py = rc_y
            if t < 0.35:
                top_w = max(0.0, math.cos(ang)) ** 2.2
                py -= top_w * (0.052 * (1.0 - t / 0.35)) * s
                pz += top_w * (0.022 * (1.0 - t / 0.35)) * s
            if t < 0.25 and math.cos(ang) < -0.3:
                bot_w = abs(math.cos(ang))
                py += bot_w * 0.058 * (1.0 - t / 0.25) * s
            rv.append(bm.verts.new((px, py, pz)))
        rings.append(rv)

    for ri in range(n_rings - 1):
        ra, rb = rings[ri], rings[ri + 1]
        for si in range(n_segs):
            sn = (si + 1) % n_segs
            bm.faces.new((ra[si], ra[sn], rb[sn], rb[si]))
    bm.faces.new(rings[-1])

    return finish_hard_surface_part(
        name=name, bm=bm, material=material, parent=parent,
        solidify_thickness=0.018 * s, subsurf_levels=1, uv_scale=2.4,
        edge_hl=0.12, wash_str=0.46, zenith_hi=1.00, zenith_lo=0.52,
    )


def add_laced_dnd_boot(
    bm_leather: bmesh.types.BMesh,
    bm_detail: bmesh.types.BMesh,
    fy: float,
    ankle_top_z: float,
    floor_z: float,
    scale: float = 1.0,
) -> None:
    """Detailed D&D adventurer boot with split cuff, tongue, eyelets, criss-cross 3D laces, bow & hollow buckle."""
    s = scale
    add_anatomical_loft(bm_leather, [
        ((0.0, fy + 0.008 * s, ankle_top_z), 0.078 * s, 0.084 * s, -4, 0),
        ((0.0, fy + 0.006 * s, ankle_top_z - 0.085 * s), 0.068 * s, 0.074 * s, -4, 0),
        ((0.0, fy + 0.004 * s, floor_z + 0.145 * s), 0.058 * s, 0.066 * s, 0, 0),
        ((0.0, fy + 0.002 * s, floor_z + 0.115 * s), 0.062 * s, 0.068 * s, 4, 0),
        ((0.0, fy - 0.006 * s, floor_z + 0.068 * s), 0.060 * s, 0.074 * s, 10, 0),
    ], segs=16)
    add_anatomical_loft(bm_leather, [
        ((0.0, fy + 0.044 * s, floor_z + 0.056 * s), 0.056 * s, 0.050 * s, 88, 0),
        ((0.0, fy - 0.036 * s, floor_z + 0.054 * s), 0.062 * s, 0.050 * s, 88, 0),
        ((0.0, fy - 0.118 * s, floor_z + 0.042 * s), 0.058 * s, 0.038 * s, 88, 0),
        ((0.0, fy - 0.168 * s, floor_z + 0.030 * s), 0.038 * s, 0.022 * s, 88, 0),
    ], segs=16)
    add_anatomical_loft(bm_leather, [
        ((0.0, fy + 0.010 * s, ankle_top_z + 0.036 * s), 0.092 * s, 0.098 * s, -4, 0),
        ((0.0, fy + 0.008 * s, ankle_top_z - 0.028 * s), 0.090 * s, 0.096 * s, -4, 0),
        ((0.0, fy + 0.006 * s, ankle_top_z - 0.056 * s), 0.078 * s, 0.084 * s, -4, 0),
    ], segs=16)
    add_anatomical_loft(bm_detail, [
        ((0.0, fy + 0.044 * s, floor_z + 0.016 * s), 0.052 * s, 0.022 * s, 90, 0),
        ((0.0, fy - 0.038 * s, floor_z + 0.013 * s), 0.058 * s, 0.015 * s, 90, 0),
        ((0.0, fy - 0.166 * s, floor_z + 0.013 * s), 0.038 * s, 0.013 * s, 90, 0),
    ], segs=14)
    add_anatomical_loft(bm_detail, [
        ((0.0, fy - 0.098 * s, floor_z + 0.044 * s), 0.061 * s, 0.041 * s, 88, 0),
        ((0.0, fy - 0.106 * s, floor_z + 0.042 * s), 0.060 * s, 0.040 * s, 88, 0),
    ], segs=14, cap_start=False, cap_end=False)

    lace_z_bot = floor_z + 0.088 * s
    lace_z_top = ankle_top_z - 0.066 * s
    n_pairs = 5
    eye_l = []
    eye_r = []
    for i in range(n_pairs):
        t = i / (n_pairs - 1)
        lz = lace_z_bot + t * (lace_z_top - lace_z_bot)
        # Follow curved shin/instep contour snugly so laces sit flush against the leather!
        ly = fy - (0.072 + t * 0.008) * s
        gap = (0.021 + t * 0.007) * s
        pl = (-gap, ly, lz)
        pr = (gap, ly, lz)
        eye_l.append(pl)
        eye_r.append(pr)
        bmesh.ops.create_uvsphere(bm_detail, u_segments=8, v_segments=6, radius=0.007 * s, matrix=Matrix.Translation(pl))
        bmesh.ops.create_uvsphere(bm_detail, u_segments=8, v_segments=6, radius=0.007 * s, matrix=Matrix.Translation(pr))

    # Continuous smooth raised leather lacing flaps (never split into beads by Subsurf!)
    flap_l = [((p[0] - 0.008 * s, p[1] + 0.004 * s, p[2]), 0.009 * s, 0.007 * s, 0, 0) for p in eye_l]
    flap_r = [((p[0] + 0.008 * s, p[1] + 0.004 * s, p[2]), 0.009 * s, 0.007 * s, 0, 0) for p in eye_r]
    add_anatomical_loft(bm_leather, flap_l, segs=8)
    add_anatomical_loft(bm_leather, flap_r, segs=8)

    _add_tube_segment(bm_detail, eye_l[0], eye_r[0], 0.0048 * s, segs=6)
    for k in range(n_pairs - 1):
        _add_tube_segment(bm_detail, eye_l[k], (eye_r[k + 1][0], eye_r[k + 1][1] - 0.003 * s, eye_r[k + 1][2]), 0.0048 * s, segs=6)
        _add_tube_segment(bm_detail, eye_r[k], (eye_l[k + 1][0], eye_l[k + 1][1] - 0.003 * s, eye_l[k + 1][2]), 0.0048 * s, segs=6)

    knot = (0.0, eye_l[-1][1] - 0.009 * s, eye_l[-1][2] + 0.006 * s)
    bmesh.ops.create_uvsphere(bm_detail, u_segments=8, v_segments=6, radius=0.009 * s, matrix=Matrix.Translation(knot))
    for sx in (-1.0, 1.0):
        _add_tube_segment(bm_detail, knot, (sx * 0.032 * s, knot[1] - 0.008 * s, knot[2] + 0.014 * s), 0.0045 * s, segs=6)
        _add_tube_segment(bm_detail, (sx * 0.032 * s, knot[1] - 0.008 * s, knot[2] + 0.014 * s), (sx * 0.024 * s, knot[1] - 0.002 * s, knot[2] - 0.004 * s), 0.0045 * s, segs=6)
        _add_tube_segment(bm_detail, knot, (sx * 0.018 * s, knot[1] - 0.006 * s, knot[2] - 0.044 * s), 0.0042 * s, segs=6)

    sz = floor_z + 0.118 * s
    add_anatomical_loft(bm_detail, [
        ((0.0, fy + 0.002 * s, sz + 0.010 * s), 0.066 * s, 0.072 * s, 0, 0),
        ((0.0, fy + 0.002 * s, sz - 0.010 * s), 0.066 * s, 0.072 * s, 0, 0),
    ], segs=16, cap_start=False, cap_end=False)
    add_hollow_buckle(bm_detail, (0.068 * s, fy - 0.006 * s, sz), width=0.034 * s, height=0.028 * s, depth=0.012 * s, bar_w=0.005 * s, rot_deg=(0, 0, 90))


def add_braided_rope_and_hook(
    bm_rope: bmesh.types.BMesh,
    bm_hook: bmesh.types.BMesh,
    center: Sequence[float],
    scale: float = 1.0,
) -> None:
    """Multi-loop coiled grappling rope + compact 3-prong iron grappling hook with eyelet ring."""
    cx, cy, cz = center
    s = scale
    for ri in range(4):
        xf = Matrix.Translation((cx, cy + ri * 0.014 * s, cz)) @ Matrix.Rotation(math.radians(78), 4, "X") @ Matrix.Rotation(math.radians(16), 4, "Y")
        segs_maj, segs_min = 20, 8
        R, r = 0.056 * s, 0.0115 * s
        rings = []
        for i in range(segs_maj):
            a = (i / segs_maj) * math.tau
            ca, sa = math.cos(a), math.sin(a)
            rv = []
            for j in range(segs_min):
                b = (j / segs_min) * math.tau + a * 3.0
                cb, sb = math.cos(b), math.sin(b)
                rr = r * (1.0 + 0.14 * math.sin(j * 3.0))
                p = Vector(((R + rr * cb) * ca, (R + rr * cb) * sa, rr * sb))
                rv.append(bm_rope.verts.new(xf @ p))
            rings.append(rv)
        for i in range(segs_maj):
            in_ = (i + 1) % segs_maj
            for j in range(segs_min):
                jn = (j + 1) % segs_min
                bm_rope.faces.new((rings[i][j], rings[in_][j], rings[in_][jn], rings[i][jn]))

    hx, hy, hz = cx, cy + 0.020 * s, cz - 0.068 * s
    _add_tube_segment(bm_hook, (hx, hy, hz + 0.018 * s), (hx, hy, hz - 0.068 * s), 0.0085 * s, segs=8)
    for k in range(3):
        ang = k * (math.tau / 3.0)
        dx, dy = math.cos(ang), math.sin(ang)
        p_mid = (hx + dx * 0.026 * s, hy + dy * 0.026 * s, hz - 0.062 * s)
        p_tip = (hx + dx * 0.038 * s, hy + dy * 0.038 * s, hz - 0.032 * s)
        _add_tube_segment(bm_hook, (hx, hy, hz - 0.068 * s), p_mid, 0.0065 * s, segs=6)
        _add_tube_segment(bm_hook, p_mid, p_tip, 0.0042 * s, segs=6)


# ---------------------------------------------------------------------------
# Reusable Geometry Builders (Hair Locks, Cloth Grids, Lofts)
# ---------------------------------------------------------------------------

def add_anatomical_loft(
    bm: bmesh.types.BMesh,
    sections: Sequence[tuple[Sequence[float], float, float, float, float]],
    segs: int = 16,
    cap_start: bool = True,
    cap_end: bool = True,
) -> None:
    if len(sections) < 2:
        return
    rings = []
    for center, rx, ry, rot_x, rot_y in sections:
        rot = Matrix.Rotation(math.radians(rot_y), 4, "Y") @ Matrix.Rotation(math.radians(rot_x), 4, "X")
        c = Vector(center)
        rv = []
        for s in range(segs):
            ang = (s / segs) * math.tau
            rv.append(bm.verts.new(c + (rot @ Vector((math.cos(ang) * rx, math.sin(ang) * ry, 0.0)))))
        rings.append(rv)
    for i in range(len(rings) - 1):
        ra, rb = rings[i], rings[i + 1]
        for s in range(segs):
            sn = (s + 1) % segs
            bm.faces.new((ra[s], ra[sn], rb[sn], rb[s]))
    if cap_start:
        bm.faces.new(list(reversed(rings[0])))
    if cap_end:
        bm.faces.new(rings[-1])


def add_sculpted_hair_strand(
    bm: bmesh.types.BMesh,
    centerline: Sequence[Sequence[float]],
    widths: Sequence[float],
    thicknesses: Sequence[float],
    roll_deg: float = 0.0,
) -> None:
    n = len(centerline)
    if n < 2:
        return
    uv_layer = bm.loops.layers.uv.get("UVMap") or bm.loops.layers.uv.new("UVMap")
    pts = [Vector(p) for p in centerline]
    profile = [(0.0, 0.72), (0.50, 0.12), (0.32, -0.35), (0.0, -0.26), (-0.32, -0.35), (-0.50, 0.12)]
    rings = []
    for i in range(n):
        t_vec = (pts[min(n - 1, i + 1)] - pts[max(0, i - 1)]).normalized()
        ref = Vector((0.0, -1.0, 0.0)) if abs(t_vec.y) < 0.85 else Vector((1.0, 0.0, 0.0))
        side_v = t_vec.cross(ref).normalized()
        out_v = side_v.cross(t_vec).normalized()
        if out_v.y > 0.25 and abs(pts[i].y) < 0.18:
            out_v = -out_v
            side_v = -side_v
        if abs(roll_deg) > 0.1:
            rr = math.radians(roll_deg)
            cs, sn = math.cos(rr), math.sin(rr)
            side_v, out_v = side_v * cs + out_v * sn, -side_v * sn + out_v * cs
        w = widths[min(i, len(widths) - 1)]
        th = thicknesses[min(i, len(thicknesses) - 1)]
        rings.append([bm.verts.new(pts[i] + side_v * (px * w) + out_v * (py * th)) for px, py in profile])

    m = len(profile)
    for i in range(n - 1):
        v0, v1 = 1.0 - (i / (n - 1)), 1.0 - ((i + 1) / (n - 1))
        ra, rb = rings[i], rings[i + 1]
        for s in range(m):
            sn = (s + 1) % m
            f = bm.faces.new((ra[s], ra[sn], rb[sn], rb[s]))
            for lp, uv in zip(f.loops, ((s / m, v0), ((s + 1) / m, v0), ((s + 1) / m, v1), (s / m, v1))):
                lp[uv_layer].uv = uv
    bm.faces.new(list(reversed(rings[0])))
    bm.faces.new(rings[-1])


def build_hem_uv_cloth_sheet(
    bm: bmesh.types.BMesh,
    rows_pts: Sequence[Sequence[Sequence[float]]],
    wrap_closed: bool = False,
) -> None:
    """Create a quad cloth grid with hem-aligned UVs (v=1 at row 0/pinned top, v=0 at last row/hem)."""
    uv_layer = bm.loops.layers.uv.get("UVMap") or bm.loops.layers.uv.new("UVMap")
    n_rows = len(rows_pts)
    n_cols = len(rows_pts[0])
    v_grid = [[bm.verts.new(p) for p in row] for row in rows_pts]
    max_c = n_cols if wrap_closed else (n_cols - 1)
    for r in range(n_rows - 1):
        v0 = 1.0 - (r / (n_rows - 1))
        v1 = 1.0 - ((r + 1) / (n_rows - 1))
        for c in range(max_c):
            cn = (c + 1) % n_cols if wrap_closed else (c + 1)
            u0 = c / max_c
            u1 = (c + 1) / max_c
            f = bm.faces.new((v_grid[r][c], v_grid[r][cn], v_grid[r + 1][cn], v_grid[r + 1][c]))
            for lp, uv in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                lp[uv_layer].uv = uv


# ---------------------------------------------------------------------------
# 4-Angle 768x768 Studio Miniature Turntable Renderer
# ---------------------------------------------------------------------------

def render_miniature_turntable(
    root_objs: Sequence[bpy.types.Object],
    out_dir: Path,
    prefix: str,
    size: int = 768,
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    all_objs = collect_hierarchy(root_objs)

    min_v = Vector((1e9, 1e9, 1e9))
    max_v = Vector((-1e9, -1e9, -1e9))
    bpy.context.view_layer.update()
    for o in all_objs:
        if o.type != "MESH":
            continue
        for corner in o.bound_box:
            wc = o.matrix_world @ Vector(corner)
            min_v.x, min_v.y, min_v.z = min(min_v.x, wc.x), min(min_v.y, wc.y), min(min_v.z, wc.z)
            max_v.x, max_v.y, max_v.z = max(max_v.x, wc.x), max(max_v.y, wc.y), max(max_v.z, wc.z)

    height = max(0.8, max_v.z - min_v.z)
    span = max(0.8, (max_v - min_v).length)
    center = (min_v + max_v) * 0.5

    temp_objs: list[bpy.types.Object] = []

    # Render-only brass-rimmed slate miniature display plinth
    bm_plinth = bmesh.new()
    bmesh.ops.create_cone(bm_plinth, cap_ends=True, cap_tris=False, segments=48, radius1=0.64, radius2=0.58, depth=0.09, matrix=Matrix.Translation((0.0, 0.0, min_v.z - 0.045)))
    m_plinth = bpy.data.materials.new("TT_SlatePlinth")
    m_plinth.use_nodes = True
    pbsdf = m_plinth.node_tree.nodes.get("Principled BSDF")
    if pbsdf:
        pbsdf.inputs["Base Color"].default_value = rgba("#242934", 1.0)
        pbsdf.inputs["Roughness"].default_value = 0.62
        pbsdf.inputs["Metallic"].default_value = 0.08
    mesh_plinth = bpy.data.meshes.new("TT_PlinthMesh")
    bm_plinth.to_mesh(mesh_plinth)
    bm_plinth.free()
    for p in mesh_plinth.polygons:
        p.use_smooth = True
    plinth_obj = bpy.data.objects.new("TT_Plinth", mesh_plinth)
    plinth_obj.data.materials.append(m_plinth)
    scene.collection.objects.link(plinth_obj)
    temp_objs.append(plinth_obj)

    bm_rim = bmesh.new()
    bmesh.ops.create_cone(bm_rim, cap_ends=False, cap_tris=False, segments=48, radius1=0.605, radius2=0.585, depth=0.018, matrix=Matrix.Translation((0.0, 0.0, min_v.z - 0.009)))
    m_rim = bpy.data.materials.new("TT_BrassRim")
    m_rim.use_nodes = True
    rbsdf = m_rim.node_tree.nodes.get("Principled BSDF")
    if rbsdf:
        rbsdf.inputs["Base Color"].default_value = rgba("#C4963F", 1.0)
        rbsdf.inputs["Roughness"].default_value = 0.28
        rbsdf.inputs["Metallic"].default_value = 0.88
    mesh_rim = bpy.data.meshes.new("TT_BrassRimMesh")
    bm_rim.to_mesh(mesh_rim)
    bm_rim.free()
    for p in mesh_rim.polygons:
        p.use_smooth = True
    rim_obj = bpy.data.objects.new("TT_BrassRim", mesh_rim)
    rim_obj.data.materials.append(m_rim)
    scene.collection.objects.link(rim_obj)
    temp_objs.append(rim_obj)

    def _add_area(lname, energy, lsize, color, loc, target):
        ld = bpy.data.lights.new(lname, type="AREA")
        ld.energy = energy
        ld.size = lsize
        ld.color = color
        lo = bpy.data.objects.new(lname, ld)
        lo.location = loc
        lo.rotation_euler = (target - loc).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(lo)
        temp_objs.append(lo)

    _add_area("TT_Key", 210.0, 2.0, (1.0, 0.94, 0.84), center + Vector((2.1, -2.6, 2.5)), center)
    _add_area("TT_Fill", 78.0, 3.0, (0.74, 0.85, 1.0), center + Vector((-2.8, -1.8, 1.4)), center)
    _add_area("TT_Rim", 175.0, 1.6, (0.84, 0.92, 1.0), center + Vector((-1.9, 2.6, 2.2)), center)

    world = bpy.data.worlds.new("TT_World")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.09, 0.11, 0.16, 1.0)
        bg.inputs["Strength"].default_value = 0.72
    scene.world = world

    cam_data = bpy.data.cameras.new("TT_Cam")
    cam_data.lens = 64.0
    cam = bpy.data.objects.new("TT_Cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    temp_objs.append(cam)

    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "PNG"
    try:
        scene.view_settings.view_transform = "AgX"
    except Exception:
        scene.view_settings.view_transform = "Filmic"

    head_target = Vector((0.0, -0.02, min_v.z + height * 0.81))
    boots_target = Vector((0.0, -0.02, min_v.z + height * 0.16))
    full_target = Vector((0.0, 0.0, min_v.z + height * 0.49))
    shots = [
        (f"{prefix}_front34.png", full_target + Vector((span * 0.56, -span * 1.44, span * 0.22)), full_target),
        (f"{prefix}_closeup.png", head_target + Vector((0.20, -0.76, 0.06)), head_target),
        (f"{prefix}_back34.png", full_target + Vector((-span * 0.66, span * 1.40, span * 0.26)), full_target),
        (f"{prefix}_side.png", full_target + Vector((-span * 1.48, -span * 0.22, span * 0.18)), full_target),
        (f"{prefix}_boots_closeup.png", boots_target + Vector((0.28, -0.74, 0.14)), boots_target),
    ]

    rendered: list[Path] = []
    for fname, cpos, tgt in shots:
        cam.location = cpos
        cam.rotation_euler = (tgt - cpos).to_track_quat("-Z", "Y").to_euler()
        out_p = out_dir / fname
        scene.render.filepath = str(out_p)
        bpy.ops.render.render(write_still=True)
        rendered.append(out_p)

    for obj in temp_objs:
        bpy.data.objects.remove(obj, do_unlink=True)
    return rendered


# ---------------------------------------------------------------------------
# Stage 5: Parametric Humanoid Locomotion (Richard Williams 8-Phase Cycles)
# ---------------------------------------------------------------------------

def _set_autoclamped_handles(action: bpy.types.Action) -> None:
    """Safely set AUTO_CLAMPED Bezier handles across Blender 4.x/5.2 layered actions."""
    fcurves = getattr(action, "fcurves", None)
    if fcurves is None:
        return
    for fc in fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = "BEZIER"
            kp.handle_left_type = "AUTO_CLAMPED"
            kp.handle_right_type = "AUTO_CLAMPED"


def push_clip_to_nla(
    clip_name: str,
    pivots: Sequence[bpy.types.Object],
    base_loc: dict[bpy.types.Object, Vector],
    base_rot: dict[bpy.types.Object, tuple[float, float, float]],
    keyframes: dict[int, dict[bpy.types.Object, tuple[tuple[float, float, float], tuple[float, float, float]]]],
) -> None:
    """Create a fresh multi-pivot Action, keyframe it, and push onto a shared-name NLA track.

    Always writes explicit location & rotation keys per frame so Blender's glTF exporter
    preserves constant rest channels (with export_optimize_animation_size=False) and Godot 4
    never resets missing tracks to (0, 0, 0).
    """
    frames_sorted = sorted(keyframes.keys())
    for p in pivots:
        ad = p.animation_data_create()
        act = bpy.data.actions.new(name=f"{clip_name}_{p.name}")
        ad.action = act
        bl = base_loc[p]
        br = base_rot[p]
        for frame in frames_sorted:
            dloc, drot = keyframes[frame].get(p, ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)))
            p.location = (bl.x + dloc[0], bl.y + dloc[1], bl.z + dloc[2])
            p.rotation_euler = (
                br[0] + math.radians(drot[0]),
                br[1] + math.radians(drot[1]),
                br[2] + math.radians(drot[2]),
            )
            p.keyframe_insert(data_path="location", frame=frame)
            p.keyframe_insert(data_path="rotation_euler", frame=frame)
        _set_autoclamped_handles(act)
        track = ad.nla_tracks.new()
        track.name = clip_name
        strip = track.strips.new(clip_name, 0, act)
        strip.frame_start = 0
        # Mute track so NLA never bleeds into subsequent clips or the exported GLB rest pose
        # (Blender 5.2 glTF export_animation_mode='NLA_TRACKS' still exports muted tracks cleanly).
        track.mute = True
        ad.action = None
        # Always restore exact rest transform so subsequent clips capture true base_loc/base_rot
        p.location = bl.copy()
        p.rotation_euler = br


LOCOMOTION_PRESETS: dict[str, dict[str, float]] = {
    "agile_rogue": {
        "walk_lean": 4.5, "walk_bob_dn": -0.022, "walk_bob_up": 0.020,
        "walk_twist": 6.0, "walk_hip_fwd": -20.0, "walk_hip_back": 20.0,
        "walk_knee_pass": 42.0, "walk_arm_swing": 16.0, "walk_elbow_base": -10.0, "walk_elbow_swing": 10.0,
        "walk_cloak": 11.0,
        "run_lean": 18.0, "run_drop": -0.032, "run_bob_dn": -0.070, "run_bob_up": 0.018,
        "run_twist": 13.0, "run_hip_fwd": -38.0, "run_hip_back": 34.0,
        "run_knee_kick": 76.0, "run_arm_fwd": -44.0, "run_arm_back": 40.0,
        "run_elbow_base": -54.0, "run_elbow_swing": 12.0,
        "run_cloak": 40.0,
    },
    "balanced_hero": {
        "walk_lean": 3.0, "walk_bob_dn": -0.018, "walk_bob_up": 0.018,
        "walk_twist": 5.0, "walk_hip_fwd": -18.0, "walk_hip_back": 18.0,
        "walk_knee_pass": 38.0, "walk_arm_swing": 14.0, "walk_elbow_base": -8.0, "walk_elbow_swing": 8.0,
        "walk_cloak": 8.0,
        "run_lean": 14.0, "run_drop": -0.024, "run_bob_dn": -0.056, "run_bob_up": 0.016,
        "run_twist": 11.0, "run_hip_fwd": -34.0, "run_hip_back": 30.0,
        "run_knee_kick": 68.0, "run_arm_fwd": -38.0, "run_arm_back": 34.0,
        "run_elbow_base": -48.0, "run_elbow_swing": 10.0,
        "run_cloak": 32.0,
    },
    "heavy_knight": {
        "walk_lean": 2.5, "walk_bob_dn": -0.020, "walk_bob_up": 0.012,
        "walk_twist": 4.0, "walk_hip_fwd": -14.0, "walk_hip_back": 14.0,
        "walk_knee_pass": 28.0, "walk_arm_swing": 10.0, "walk_elbow_base": -12.0, "walk_elbow_swing": 5.0,
        "walk_cloak": 6.0,
        "run_lean": 11.0, "run_drop": -0.020, "run_bob_dn": -0.044, "run_bob_up": 0.010,
        "run_twist": 8.0, "run_hip_fwd": -26.0, "run_hip_back": 24.0,
        "run_knee_kick": 52.0, "run_arm_fwd": -28.0, "run_arm_back": 26.0,
        "run_elbow_base": -44.0, "run_elbow_swing": 8.0,
        "run_cloak": 22.0,
    },
    "robed_caster": {
        "walk_lean": 2.0, "walk_bob_dn": -0.010, "walk_bob_up": 0.012,
        "walk_twist": 3.5, "walk_hip_fwd": -12.0, "walk_hip_back": 12.0,
        "walk_knee_pass": 24.0, "walk_arm_swing": 10.0, "walk_elbow_base": -14.0, "walk_elbow_swing": 6.0,
        "walk_cloak": 9.0,
        "run_lean": 10.0, "run_drop": -0.016, "run_bob_dn": -0.032, "run_bob_up": 0.014,
        "run_twist": 7.5, "run_hip_fwd": -24.0, "run_hip_back": 22.0,
        "run_knee_kick": 46.0, "run_arm_fwd": -26.0, "run_arm_back": 24.0,
        "run_elbow_base": -40.0, "run_elbow_swing": 8.0,
        "run_cloak": 26.0,
    },
}


def author_humanoid_locomotion_clips(
    rig_pivots: dict[str, bpy.types.Object | None],
    preset: str = "agile_rogue",
    fps: int = 30,
) -> tuple[list[bpy.types.Object], dict[bpy.types.Object, Vector], dict[bpy.types.Object, tuple[float, float, float]]]:
    """Author phase-locked 8-phase Richard Williams 'walk' (32f) and 'run' (24f) NLA clips.

    Coordinate convention (Blender Z-up, actor facing -Y, limbs hanging down -Z):
      - BodyRoot: +rx = forward lean, +rz = counter-clockwise torso yaw
      - Hip / Shoulder: -rx = swing FORWARD (-Y), +rx = swing BACKWARD (+Y)
      - Knee: +rx = natural backward bend
      - Elbow: -rx = natural forward bend
    """
    p = LOCOMOTION_PRESETS.get(preset, LOCOMOTION_PRESETS["balanced_hero"])
    scene = bpy.context.scene
    scene.render.fps = fps

    body = rig_pivots.get("body")
    head = rig_pivots.get("head")
    l_arm = rig_pivots.get("left_arm")
    r_arm = rig_pivots.get("right_arm")
    l_elb = rig_pivots.get("left_elbow")
    r_elb = rig_pivots.get("right_elbow")
    l_leg = rig_pivots.get("left_leg")
    r_leg = rig_pivots.get("right_leg")
    l_knee = rig_pivots.get("left_knee")
    r_knee = rig_pivots.get("right_knee")
    cloak = rig_pivots.get("cloak")

    ordered = [o for o in (body, head, l_arm, r_arm, l_elb, r_elb, l_leg, r_leg, l_knee, r_knee, cloak) if o is not None]
    base_loc: dict[bpy.types.Object, Vector] = {}
    base_rot: dict[bpy.types.Object, tuple[float, float, float]] = {}
    for obj in ordered:
        obj.rotation_mode = "XYZ"
        base_loc[obj] = obj.location.copy()
        base_rot[obj] = (obj.rotation_euler.x, obj.rotation_euler.y, obj.rotation_euler.z)

    def _put(d: dict, obj: bpy.types.Object | None, dloc: tuple[float, float, float], drot: tuple[float, float, float]) -> None:
        if obj is not None:
            d[obj] = (dloc, drot)

    # ---- WALK: 32 frames (1.067s @ 30fps), exact 8-phase stride (0,4,8,12,16,20,24,28,32) ----
    # (dz, roll_y, twist_z, l_hip, l_knee, r_hip, r_knee, l_sh, l_el, r_sh, r_el, cloak_x, cloak_z)
    wl = p["walk_lean"]
    wb_d, wb_u = p["walk_bob_dn"], p["walk_bob_up"]
    wt = p["walk_twist"]
    hf, hb = p["walk_hip_fwd"], p["walk_hip_back"]
    kp = p["walk_knee_pass"]
    asw = p["walk_arm_swing"]
    eb, es = p["walk_elbow_base"], p["walk_elbow_swing"]
    wc = p["walk_cloak"]

    walk_phases = [
        (0.00, 0.0,  wt,       hf,        6.0, hb,       14.0,  asw,       eb - 2.0, -asw,      eb - es,  wc,       -4.0),  # L Contact
        (wb_d, 2.5,  wt*0.8,   hf*0.70,  16.0, hb*0.50,  26.0,  asw*0.80,  eb - es,  -asw*0.80, eb - 4.0, wc + 2.5, -5.0),  # L Down
        (wb_u, 1.5,  0.0,      -2.0,     10.0,  4.0,     kp,    0.0,       eb - 4.0,  0.0,      eb - 4.0, wc + 1.0,  0.0),  # L Passing
        (wb_u*0.7, -1.5, -wt*0.6, hb*0.60, 8.0, hf*0.85, 22.0, -asw*0.70,  eb - 2.0,  asw*0.70, eb - es,  wc + 3.0,  4.0),  # L Up/Push
        (0.00, 0.0, -wt,       hb,       14.0, hf,        6.0, -asw,       eb - es,   asw,      eb - 2.0, wc,        4.0),  # R Contact
        (wb_d, -2.5, -wt*0.8,  hb*0.50,  26.0, hf*0.70,  16.0, -asw*0.80,  eb - 4.0,  asw*0.80, eb - es,  wc + 2.5,  5.0),  # R Down
        (wb_u, -1.5, 0.0,       4.0,     kp,   -2.0,     10.0,  0.0,       eb - 4.0,  0.0,      eb - 4.0, wc + 1.0,  0.0),  # R Passing
        (wb_u*0.7, 1.5, wt*0.6, hf*0.85, 22.0, hb*0.60,   8.0,  asw*0.70,  eb - es,  -asw*0.70, eb - 2.0, wc + 3.0, -4.0),  # R Up/Push
    ]
    walk_kf: dict[int, dict] = {}
    for idx in range(9):
        fr = idx * 4
        dz, ry, rz, lh, lk, rh, rk, ls, le, rs, re, cx, cz = walk_phases[idx % 8]
        pose: dict = {}
        _put(pose, body,   (0.0, 0.0, dz), (wl, ry, rz))
        _put(pose, head,   (0.0, 0.0, 0.0), (-wl * 0.72, -ry * 0.5, -rz * 0.80))
        _put(pose, l_leg,  (0.0, 0.0, 0.0), (lh, 0.0, 0.0))
        _put(pose, r_leg,  (0.0, 0.0, 0.0), (rh, 0.0, 0.0))
        _put(pose, l_knee, (0.0, 0.0, 0.0), (lk, 0.0, 0.0))
        _put(pose, r_knee, (0.0, 0.0, 0.0), (rk, 0.0, 0.0))
        _put(pose, l_arm,  (0.0, 0.0, 0.0), (ls, 0.0, 0.0))
        _put(pose, r_arm,  (0.0, 0.0, 0.0), (rs, 0.0, 0.0))
        _put(pose, l_elb,  (0.0, 0.0, 0.0), (le, 0.0, 0.0))
        _put(pose, r_elb,  (0.0, 0.0, 0.0), (re, 0.0, 0.0))
        _put(pose, cloak,  (0.0, 0.0, 0.0), (cx, 0.0, cz))
        walk_kf[fr] = pose
    push_clip_to_nla("walk", ordered, base_loc, base_rot, walk_kf)

    # ---- RUN: 24 frames (0.80s @ 30fps), exact 8-phase athletic sprint (0,3,6,9,12,15,18,21,24) ----
    rl = p["run_lean"]
    rd = p["run_drop"]
    rb_d, rb_u = p["run_bob_dn"], p["run_bob_up"]
    rt = p["run_twist"]
    rhf, rhb = p["run_hip_fwd"], p["run_hip_back"]
    rkk = p["run_knee_kick"]
    raf, rab = p["run_arm_fwd"], p["run_arm_back"]
    reb, res = p["run_elbow_base"], p["run_elbow_swing"]
    rc = p["run_cloak"]

    run_phases = [
        (rd,   2.0,  rt,       rhf*0.90, 18.0, rhb,       16.0, rab,       reb - 4.0, raf,       reb - res, rc,       -10.0),  # L Contact
        (rb_d, 3.5,  rt*0.7,   rhf*0.42, 30.0, rhb*0.65,  48.0, rab*0.70,  reb - res, raf*0.70,  reb,       rc + 5.0, -12.0),  # L Absorb
        (rd*0.5, 1.0, 0.0,     8.0,      14.0,  8.0,      rkk,   0.0,      reb - 6.0,  0.0,      reb - 6.0, rc + 3.0,   0.0),  # L Drive/Kick
        (rb_u, -2.0, -rt*0.7,  rhb*0.82, 22.0, rhf*1.08,  44.0, raf*0.82,  reb - res, rab*0.82,  reb - 2.0, rc + 6.0,   9.0),  # L Flight/KneeUp
        (rd,  -2.0, -rt,       rhb,      16.0, rhf*0.90,  18.0, raf,       reb - res, rab,       reb - 4.0, rc,        10.0),  # R Contact
        (rb_d, -3.5, -rt*0.7,  rhb*0.65, 48.0, rhf*0.42,  30.0, raf*0.70,  reb,       rab*0.70,  reb - res, rc + 5.0,  12.0),  # R Absorb
        (rd*0.5, -1.0, 0.0,    8.0,      rkk,   8.0,      14.0,  0.0,      reb - 6.0,  0.0,      reb - 6.0, rc + 3.0,   0.0),  # R Drive/Kick
        (rb_u,  2.0,  rt*0.7,  rhf*1.08, 44.0, rhb*0.82,  22.0, rab*0.82,  reb - 2.0, raf*0.82,  reb - res, rc + 6.0,  -9.0),  # R Flight/KneeUp
    ]
    run_kf: dict[int, dict] = {}
    for idx in range(9):
        fr = idx * 3
        dz, ry, rz, lh, lk, rh, rk, ls, le, rs, re, cx, cz = run_phases[idx % 8]
        pose = {}
        _put(pose, body,   (0.0, 0.0, dz), (rl, ry, rz))
        _put(pose, head,   (0.0, 0.0, 0.0), (-rl * 0.78, -ry * 0.5, -rz * 0.85))
        _put(pose, l_leg,  (0.0, 0.0, 0.0), (lh, 0.0, 0.0))
        _put(pose, r_leg,  (0.0, 0.0, 0.0), (rh, 0.0, 0.0))
        _put(pose, l_knee, (0.0, 0.0, 0.0), (lk, 0.0, 0.0))
        _put(pose, r_knee, (0.0, 0.0, 0.0), (rk, 0.0, 0.0))
        _put(pose, l_arm,  (0.0, 0.0, 0.0), (ls, 0.0, 0.0))
        _put(pose, r_arm,  (0.0, 0.0, 0.0), (rs, 0.0, 0.0))
        _put(pose, l_elb,  (0.0, 0.0, 0.0), (le, 0.0, 0.0))
        _put(pose, r_elb,  (0.0, 0.0, 0.0), (re, 0.0, 0.0))
        _put(pose, cloak,  (0.0, 0.0, 0.0), (cx, 0.0, cz))
        run_kf[fr] = pose
    push_clip_to_nla("run", ordered, base_loc, base_rot, run_kf)

    return ordered, base_loc, base_rot
