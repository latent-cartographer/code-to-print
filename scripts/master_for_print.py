#!/usr/bin/env python3
"""
Code-to-Print 3D Mastering, Custom Socketed Base, DFM Audit & Video-GLB Exporter.
Self-contained & portable across any workspace.

Deliverables written to --out-dir:
  1. <slug>_figure.stl                     Watertight Z-up figure mesh (mm)
  2. <slug>_base_socketed.stl              Procedural chamfered display base w/ +0.25mm foot sockets
  3. <slug>_separate_for_painting.3mf      Multi-part plate for monochrome PLA + acrylic painting
  4. <slug>_merged_onepiece.3mf            Boolean-fused one-piece statue + base
  5. video_figure.glb                      Smooth-normal Y-up figure (1 unit = 100mm) for showcase renderer
  6. video_base.glb                        Hard-edge CAD-normal Y-up base (1 unit = 100mm) for renderer
  7. video_meta.json                       Exact seated Y, dimensions & triangle counts for renderer
  8. qa_contact_sheet.png                  6-view clay + Bambu Lab A1 overhang heatmap QA sheet
  9. dfm_report.json                       Watertightness, foot-leveling delta, weight & overhang metrics
 10. slicer_presets/*.json                 Bambu Studio importable process presets (0.4mm & 0.2mm)

Usage:
  uv run --project ~/.gemini/config/skills/code-to-print python \
    ~/.gemini/config/skills/code-to-print/scripts/master_for_print.py \
    raw_3d/model_raw.glb --out-dir outputs/ --height 180 --name "Ultraman Belial"
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
from pathlib import Path
from typing import Any

import manifold3d
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
import numpy as np
from scipy import ndimage
from skimage import measure
import trimesh


SKILL_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = SKILL_ROOT / "templates"


DEFAULT_SPEC: dict[str, Any] = {
    "printer": {
        "model": "Bambu Lab A1",
        "nozzle_mm": 0.4,
        "build_volume_mm": [256.0, 256.0, 256.0],
    },
    "geometry": {
        "target_height_mm": 180.0,
        "min_wall_warning_mm": 1.0,
        "voxel_remesh_pitch_mm": 0.50,
        "thin_feature_reinforce_mm": 0.35,
        "taubin_smooth_iterations": 5,
        "overhang_warn_deg": 45.0,
        "overhang_critical_deg": 60.0,
        "pla_density_g_per_cm3": 1.24,
        "estimated_effective_fill_ratio": 0.32,
    },
    "display_base": {
        "enabled": True,
        "style": "octagonal",
        "height_mm": 14.0,
        "margin_xy_mm": 16.0,
        "chamfer_mm": 3.5,
        "inner_recess_mm": 1.2,
        "foot_socket_depth_mm": 2.2,
        "foot_socket_clearance_xy_mm": 0.25,
    },
    "bambu_studio_recommended": {
        "tilt_backward_deg": "15-25",
        "layer_height_mm": 0.12,
        "wall_loops": 3,
        "wall_sequence": "inner wall/outer wall",
        "sparse_infill": "15% gyroid",
        "support_type": "tree(auto) / tree_slim",
        "support_threshold_angle_deg": 30,
        "support_on_build_plate_only": False,
        "support_top_z_distance_mm": 0.16,
        "support_interface_top_layers": 2,
        "overhang_speeds_mm_s": {"3_4": 20, "4_4": 10},
        "z_hop_mm": 0.4,
        "brim_mm": 5,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower()).strip("_")
    return slug or "model"


# ---------------------------------------------------------------------------
# Manifold3D <-> Trimesh Helpers
# ---------------------------------------------------------------------------

def trimesh_to_manifold(mesh: trimesh.Trimesh) -> manifold3d.Manifold:
    m_mesh = manifold3d.Mesh(
        vert_properties=np.ascontiguousarray(mesh.vertices, dtype=np.float32),
        tri_verts=np.ascontiguousarray(mesh.faces, dtype=np.uint32),
    )
    m_mesh.merge()
    return manifold3d.Manifold(m_mesh)


def manifold_to_trimesh(mani: manifold3d.Manifold) -> trimesh.Trimesh:
    m_mesh = mani.to_mesh()
    verts = np.asarray(m_mesh.vert_properties[:, :3], dtype=np.float64)
    faces = np.asarray(m_mesh.tri_verts, dtype=np.int64)
    out = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    out.fix_normals()
    return out


# ---------------------------------------------------------------------------
# Mesh Loading, Orientation, Repair & Foot-Level Audit
# ---------------------------------------------------------------------------

def load_any_mesh(path: Path) -> trimesh.Trimesh:
    loaded = trimesh.load(path, force=None)
    if isinstance(loaded, trimesh.Scene):
        meshes = [g for g in loaded.geometry.values() if isinstance(g, trimesh.Trimesh) and len(g.faces) > 0]
        if not meshes:
            raise ValueError(f"No triangle meshes found in scene: {path}")
        mesh = loaded.to_mesh()
        if isinstance(mesh, list):
            mesh = trimesh.util.concatenate(mesh)
    elif isinstance(loaded, trimesh.Trimesh):
        mesh = loaded.copy()
    else:
        raise ValueError(f"Unsupported mesh type loaded from {path}: {type(loaded)}")

    mesh = trimesh.Trimesh(vertices=mesh.vertices.copy(), faces=mesh.faces.copy(), process=True)
    mesh.remove_unreferenced_vertices()
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.update_faces(mesh.unique_faces())
    return mesh


def keep_largest_components(mesh: trimesh.Trimesh, min_ratio: float = 0.01) -> trimesh.Trimesh:
    parts = mesh.split(only_watertight=False)
    if len(parts) <= 1:
        return mesh
    vols = [max(abs(p.volume), p.area * 1e-3) for p in parts]
    max_v = max(vols)
    kept = [p for p, v in zip(parts, vols) if v >= max_v * min_ratio]
    if not kept:
        kept = [parts[int(np.argmax(vols))]]
    if len(kept) < len(parts):
        print(f"[clean] Removed {len(parts) - len(kept)} tiny floating mesh fragment(s).")
    return trimesh.util.concatenate(kept) if len(kept) > 1 else kept[0]


def orient_and_scale(
    mesh: trimesh.Trimesh,
    source_path: Path | None,
    target_height_mm: float,
    up_axis: str = "auto",
    rotate_z_deg: float = 0.0,
) -> trimesh.Trimesh:
    mesh = mesh.copy()
    if up_axis == "auto":
        ext = source_path.suffix.lower() if source_path else ""
        if ext in {".glb", ".gltf"}:
            up_axis = "y"
        else:
            extents = mesh.extents
            up_axis = "y" if extents[1] > extents[2] * 1.15 else "z"

    if up_axis == "y":
        rot_x = trimesh.transformations.rotation_matrix(math.radians(90.0), [1, 0, 0])
        mesh.apply_transform(rot_x)
        print("[orient] Converted Y-up mesh -> Z-up (+90 deg X).")

    if abs(rotate_z_deg) > 1e-6:
        rot_z = trimesh.transformations.rotation_matrix(math.radians(rotate_z_deg), [0, 0, 1])
        mesh.apply_transform(rot_z)
        print(f"[orient] Applied Z rotation: {rotate_z_deg:.1f} deg.")

    h = float(mesh.extents[2])
    if h <= 1e-6:
        raise ValueError("Mesh has zero height along Z axis.")
    mesh.apply_scale(target_height_mm / h)

    bounds = mesh.bounds
    cx = 0.5 * (bounds[0, 0] + bounds[1, 0])
    cy = 0.5 * (bounds[0, 1] + bounds[1, 1])
    z_min = bounds[0, 2]
    mesh.apply_translation([-cx, -cy, -z_min])
    return mesh


def voxel_remesh_watertight(
    mesh: trimesh.Trimesh,
    pitch_mm: float = 0.50,
    reinforce_thin_mm: float = 0.0,
    min_feature_mm: float = 1.4,
    smooth_iters: int = 5,
) -> trimesh.Trimesh:
    print(f"[repair] Voxel remeshing at pitch={pitch_mm:.2f} mm (reinforce_thin={reinforce_thin_mm:.2f} mm)...")
    vg = mesh.voxelized(pitch=pitch_mm)
    mat = vg.matrix.copy()

    pad = max(4, int(math.ceil((min_feature_mm + reinforce_thin_mm) / pitch_mm)) + 3)
    padded = np.pad(mat, pad_width=pad, mode="constant", constant_values=False)
    padded = ndimage.binary_closing(padded, iterations=1)
    padded = ndimage.binary_fill_holes(padded)

    if reinforce_thin_mm > 0.0:
        r_min = max(1, int(round((min_feature_mm * 0.5) / pitch_mm)))
        r_add = max(1, int(round(reinforce_thin_mm / pitch_mm)))

        def _ball(r: int) -> np.ndarray:
            g = np.ogrid[-r:r + 1, -r:r + 1, -r:r + 1]
            return (g[0] ** 2 + g[1] ** 2 + g[2] ** 2) <= r ** 2

        thick_core = ndimage.binary_opening(padded, structure=_ball(r_min))
        thin_parts = padded & (~thick_core)
        if np.any(thin_parts):
            dilated_thin = ndimage.binary_dilation(thin_parts, structure=_ball(r_add))
            padded = ndimage.binary_fill_holes(padded | dilated_thin)
            print(f"[repair] Selectively reinforced thin claws/tips by ~{reinforce_thin_mm:.2f} mm.")

    field = ndimage.gaussian_filter(padded.astype(np.float32), sigma=0.75)
    verts, faces, _, _ = measure.marching_cubes(field, level=0.5, spacing=(pitch_mm, pitch_mm, pitch_mm))
    origin = vg.transform[:3, 3] - np.array([pad, pad, pad], dtype=np.float64) * pitch_mm
    verts = verts + origin

    out = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    out.fix_normals()
    if smooth_iters > 0:
        trimesh.smoothing.filter_taubin(out, lamb=0.45, nu=-0.48, iterations=smooth_iters)
        out.fix_normals()

    out.apply_translation([0.0, 0.0, -out.bounds[0, 2]])
    return out


def ensure_printable_manifold(
    mesh: trimesh.Trimesh,
    spec: dict[str, Any],
    force_remesh: bool = False,
    reinforce_thin: bool = False,
) -> tuple[trimesh.Trimesh, manifold3d.Manifold, bool]:
    geom_spec = spec["geometry"]
    need_remesh = force_remesh or reinforce_thin

    if not need_remesh:
        trimesh.repair.fill_holes(mesh)
        trimesh.repair.fix_winding(mesh)
        trimesh.repair.fix_normals(mesh)
        if mesh.is_watertight and mesh.is_volume:
            mani = trimesh_to_manifold(mesh)
            if mani.status() == manifold3d.Error.NoError and not mani.is_empty():
                print("[repair] Input mesh is already a valid watertight manifold; preserving full sculpted sharpness.")
                return mesh, mani, False
        print("[repair] Mesh is not watertight manifold; triggering automatic watertight voxel repair.")
        need_remesh = True

    pitch = float(geom_spec.get("voxel_remesh_pitch_mm", 0.50))
    max_dim = float(np.max(mesh.extents))
    pitch = max(pitch, max_dim / 300.0)
    reinf_mm = float(geom_spec.get("thin_feature_reinforce_mm", 0.35)) if reinforce_thin else 0.0
    smooth_iters = int(geom_spec.get("taubin_smooth_iterations", 5))

    repaired = voxel_remesh_watertight(
        mesh,
        pitch_mm=pitch,
        reinforce_thin_mm=reinf_mm,
        min_feature_mm=float(geom_spec.get("min_wall_warning_mm", 1.0)) * 1.4,
        smooth_iters=smooth_iters,
    )
    mani = trimesh_to_manifold(repaired)
    return repaired, mani, True


def audit_foot_leveling(mesh: trimesh.Trimesh) -> dict[str, Any]:
    """Check whether left (-X) and right (+X) stance feet sit evenly on the Z=0 build plate."""
    verts = mesh.vertices
    lower = verts[verts[:, 2] <= min(18.0, mesh.extents[2] * 0.14)]
    left = lower[lower[:, 0] < -2.0]
    right = lower[lower[:, 0] > 2.0]
    if len(left) < 10 or len(right) < 10:
        return {"left_z_min_mm": 0.0, "right_z_min_mm": 0.0, "delta_mm": 0.0, "level_ok": True}
    lz = float(left[:, 2].min())
    rz = float(right[:, 2].min())
    delta = abs(lz - rz)
    return {
        "left_z_min_mm": round(lz, 3),
        "right_z_min_mm": round(rz, 3),
        "delta_mm": round(delta, 3),
        "level_ok": bool(delta <= 0.35),
    }


def auto_level_feet(
    mesh: trimesh.Trimesh,
    target_height_mm: float,
    max_delta_to_correct_mm: float = 4.0,
    max_roll_deg: float = 3.0,
) -> trimesh.Trimesh:
    """Apply subtle Y-axis roll correction so left/right planted feet sit dead-level (<= 0.02 mm)."""
    mesh = mesh.copy()
    initial = audit_foot_leveling(mesh)
    if initial["delta_mm"] <= 0.05 or initial["delta_mm"] > max_delta_to_correct_mm:
        return mesh

    total_roll_deg = 0.0
    for _ in range(4):
        verts = mesh.vertices
        lower = verts[verts[:, 2] <= min(18.0, mesh.extents[2] * 0.14)]
        left = lower[lower[:, 0] < -2.0]
        right = lower[lower[:, 0] > 2.0]
        if len(left) < 10 or len(right) < 10:
            break
        l_idx = int(np.argmin(left[:, 2]))
        r_idx = int(np.argmin(right[:, 2]))
        lx, lz = float(left[l_idx, 0]), float(left[l_idx, 2])
        rx, rz = float(right[r_idx, 0]), float(right[r_idx, 2])
        delta = abs(rz - lz)
        if delta <= 0.015 or (rx - lx) < 5.0:
            break
        # Rotate around Y axis: z' = -x*sin(theta) + z*cos(theta) => tan(theta) = (rz - lz) / (rx - lx)
        step_deg = math.degrees(math.atan2(rz - lz, rx - lx))
        remaining = max_roll_deg - abs(total_roll_deg)
        if remaining <= 1e-4:
            break
        step_deg = max(-remaining, min(remaining, step_deg))
        rot_y = trimesh.transformations.rotation_matrix(math.radians(step_deg), [0, 1, 0])
        mesh.apply_transform(rot_y)
        total_roll_deg += step_deg
        mesh.apply_translation([0.0, 0.0, -float(mesh.bounds[0, 2])])

    if abs(total_roll_deg) > 1e-4:
        h = float(mesh.extents[2])
        if h > 1e-6:
            mesh.apply_scale(target_height_mm / h)
        bounds = mesh.bounds
        cx = 0.5 * (bounds[0, 0] + bounds[1, 0])
        cy = 0.5 * (bounds[0, 1] + bounds[1, 1])
        mesh.apply_translation([-cx, -cy, -float(bounds[0, 2])])
        after = audit_foot_leveling(mesh)
        print(
            f"[level] Auto-leveled stance feet by {total_roll_deg:+.3f} deg Y-roll: "
            f"delta {initial['delta_mm']:.3f} mm -> {after['delta_mm']:.3f} mm."
        )
    return mesh


# ---------------------------------------------------------------------------
# Procedural Chamfered Display Base + Precision +0.25mm Boolean Foot Sockets
# ---------------------------------------------------------------------------

def _beveled_polygon_prism(
    radii_xy: tuple[float, float],
    n_sides: int,
    height: float,
    chamfer: float,
    angle_offset_deg: float = 22.5,
) -> manifold3d.Manifold:
    rx, ry = radii_xy
    angles = np.linspace(0, 2 * math.pi, n_sides, endpoint=False) + math.radians(angle_offset_deg)
    pts_outer = [[rx * math.cos(a), ry * math.sin(a)] for a in angles]

    h_lower = max(1.0, height - chamfer)
    cs_outer = manifold3d.CrossSection([pts_outer])
    lower = manifold3d.Manifold.extrude(cs_outer, h_lower)

    rx_top = max(5.0, rx - chamfer)
    ry_top = max(5.0, ry - chamfer)
    pts_top = [[rx_top * math.cos(a), ry_top * math.sin(a)] for a in angles]
    cs_top = manifold3d.CrossSection([pts_top])

    slab_bot = manifold3d.Manifold.extrude(cs_outer, 0.2).translate([0.0, 0.0, h_lower - 0.1])
    slab_top = manifold3d.Manifold.extrude(cs_top, 0.2).translate([0.0, 0.0, height - 0.2])
    bevel = manifold3d.Manifold.batch_hull([slab_bot, slab_top])
    return lower + bevel


def build_display_base(
    figure_mesh: trimesh.Trimesh,
    figure_mani: manifold3d.Manifold,
    spec: dict[str, Any],
    style: str = "octagonal",
) -> tuple[trimesh.Trimesh, manifold3d.Manifold, trimesh.Trimesh]:
    bspec = spec["display_base"]
    base_h = float(bspec.get("height_mm", 14.0))
    margin_xy = float(bspec.get("margin_xy_mm", 16.0))
    chamfer = float(bspec.get("chamfer_mm", 3.5))
    recess = float(bspec.get("inner_recess_mm", 1.2))
    socket_depth = float(bspec.get("foot_socket_depth_mm", 2.2))
    clearance_xy = float(bspec.get("foot_socket_clearance_xy_mm", 0.25))

    verts = figure_mesh.vertices
    foot_verts = verts[verts[:, 2] <= min(14.0, figure_mesh.extents[2] * 0.12)]
    if len(foot_verts) < 10:
        foot_verts = verts

    fx_min, fy_min = foot_verts[:, 0].min(), foot_verts[:, 1].min()
    fx_max, fy_max = foot_verts[:, 0].max(), foot_verts[:, 1].max()
    foot_cx = 0.5 * (fx_min + fx_max)
    foot_cy = 0.5 * (fy_min + fy_max)

    half_x = max(0.5 * (fx_max - fx_min) + margin_xy, figure_mesh.extents[0] * 0.42, 42.0)
    half_y = max(0.5 * (fy_max - fy_min) + margin_xy, figure_mesh.extents[1] * 0.42, 34.0)
    half_x = min(half_x, 120.0)
    half_y = min(half_y, 120.0)

    n_sides = 64 if style == "circular" else 8
    ang_off = 0.0 if style == "circular" else 22.5
    base = _beveled_polygon_prism((half_x, half_y), n_sides=n_sides, height=base_h, chamfer=chamfer, angle_offset_deg=ang_off)

    # Recessed accent groove ring on top deck
    ring_outer_x, ring_outer_y = half_x - chamfer - 3.0, half_y - chamfer - 3.0
    ring_inner_x, ring_inner_y = ring_outer_x - 2.4, ring_outer_y - 2.4
    if ring_inner_x > 14.0 and ring_inner_y > 14.0:
        angles = np.linspace(0, 2 * math.pi, n_sides, endpoint=False) + math.radians(ang_off)
        poly_out = [[ring_outer_x * math.cos(a), ring_outer_y * math.sin(a)] for a in angles]
        poly_in = [[ring_inner_x * math.cos(a), ring_inner_y * math.sin(a)] for a in angles]
        cs_groove = manifold3d.CrossSection([poly_out]) - manifold3d.CrossSection([poly_in])
        groove = manifold3d.Manifold.extrude(cs_groove, recess + 0.5).translate([0.0, 0.0, base_h - recess])
        base = base - groove

    # Front orientation V-chevron tab on -Y edge (makes front alignment unambiguous)
    if style != "circular":
        chevron = manifold3d.CrossSection([
            [
                [-15.0, -half_y + 2.0],
                [0.0, -half_y - 5.2],
                [15.0, -half_y + 2.0],
                [9.5, -half_y + 4.8],
                [0.0, -half_y - 0.8],
                [-9.5, -half_y + 4.8],
            ]
        ])
        chevron_3d = manifold3d.Manifold.extrude(chevron, base_h - chamfer - 1.0)
        base = base + chevron_3d

    base = base.translate([foot_cx, foot_cy, 0.0])

    # 8-direction Minkowski radial offset cutter for fixed +clearance_xy slip fit
    fig_sunk = figure_mani.translate([0.0, 0.0, base_h - socket_depth])
    cutters = [fig_sunk]
    for k in range(8):
        ang = k * math.pi / 4.0
        cutters.append(fig_sunk.translate([clearance_xy * math.cos(ang), clearance_xy * math.sin(ang), 0.0]))
    cutters.append(fig_sunk.translate([0.0, 0.0, 1.5]))
    socket_cutter = manifold3d.Manifold.batch_boolean(cutters, manifold3d.OpType.Add)

    base_with_sockets = base - socket_cutter
    base_mesh = manifold_to_trimesh(base_with_sockets)

    fig_merged_pos = figure_mani.translate([0.0, 0.0, base_h - 0.8])
    merged_mesh = manifold_to_trimesh(base + fig_merged_pos)

    print(
        f"[base] Generated {style} base ({base_mesh.extents[0]:.1f} x {base_mesh.extents[1]:.1f} x "
        f"{base_mesh.extents[2]:.1f} mm) w/ {socket_depth:.1f} mm sockets (+{clearance_xy:.2f} mm XY)."
    )
    return base_mesh, base_with_sockets, merged_mesh


# ---------------------------------------------------------------------------
# DFM Audit & 6-View + Overhang Heatmap QA Sheet
# ---------------------------------------------------------------------------

def run_dfm_audit(
    figure_mesh: trimesh.Trimesh,
    base_mesh: trimesh.Trimesh | None,
    spec: dict[str, Any],
    was_remeshed: bool,
) -> dict[str, Any]:
    build_vol = spec["printer"]["build_volume_mm"]
    gspec = spec["geometry"]
    warn_deg = float(gspec.get("overhang_warn_deg", 45.0))
    crit_deg = float(gspec.get("overhang_critical_deg", 60.0))

    nz = figure_mesh.face_normals[:, 2]
    areas = figure_mesh.area_faces
    z_cent = figure_mesh.triangles_center[:, 2]
    airborne = z_cent > 0.8

    warn_thresh = -math.sin(math.radians(warn_deg))
    crit_thresh = -math.sin(math.radians(crit_deg))

    total_area = float(np.sum(areas)) + 1e-9
    warn_area = float(np.sum(areas[airborne & (nz < warn_thresh)]))
    crit_area = float(np.sum(areas[airborne & (nz < crit_thresh)]))

    fig_ext = [round(float(v), 2) for v in figure_mesh.extents]
    fits_a1 = all(e <= b - 2.0 for e, b in zip(fig_ext, build_vol))
    foot_level = audit_foot_leveling(figure_mesh)

    vol_cm3 = abs(float(figure_mesh.volume)) / 1000.0
    base_vol_cm3 = abs(float(base_mesh.volume)) / 1000.0 if base_mesh is not None else 0.0
    density = float(gspec.get("pla_density_g_per_cm3", 1.24))
    eff_fill = float(gspec.get("estimated_effective_fill_ratio", 0.32))

    return {
        "printer": spec["printer"]["model"],
        "build_volume_mm": build_vol,
        "figure_dimensions_mm": {"x": fig_ext[0], "y": fig_ext[1], "z": fig_ext[2]},
        "fits_bambu_a1_plate": fits_a1,
        "watertight": bool(figure_mesh.is_watertight),
        "is_volume": bool(figure_mesh.is_volume),
        "was_voxel_remeshed": was_remeshed,
        "foot_leveling": foot_level,
        "figure_triangles": int(len(figure_mesh.faces)),
        "figure_vertices": int(len(figure_mesh.vertices)),
        "figure_volume_cm3": round(vol_cm3, 2),
        "base_volume_cm3": round(base_vol_cm3, 2),
        "estimated_pla_grams_figure": round(vol_cm3 * density * eff_fill, 1),
        "estimated_pla_grams_with_base": round((vol_cm3 + base_vol_cm3) * density * eff_fill, 1),
        "overhang_warn_percent_gt45deg": round(100.0 * warn_area / total_area, 2),
        "overhang_critical_percent_gt60deg": round(100.0 * crit_area / total_area, 2),
        "recommended_bambu_studio_settings": spec["bambu_studio_recommended"],
    }


def _simplify_for_preview(mesh: trimesh.Trimesh, target_max_faces: int = 28000) -> trimesh.Trimesh:
    """Hole-free 3D grid vertex-clustering used ONLY for fast 2D QA preview rendering."""
    if len(mesh.faces) <= target_max_faces:
        return mesh
    verts = mesh.vertices
    faces = mesh.faces
    ext = float(np.max(mesh.extents))
    grid_res = max(55.0, min(140.0, math.sqrt(target_max_faces / 2.2)))
    cell = ext / grid_res
    quant = np.floor((verts - verts.min(axis=0)) / cell).astype(np.int64)
    _, inv = np.unique(quant, axis=0, return_inverse=True)

    n_new = int(inv.max()) + 1
    new_verts = np.zeros((n_new, 3), dtype=np.float64)
    counts = np.bincount(inv, minlength=n_new).astype(np.float64)
    for axis in range(3):
        new_verts[:, axis] = np.bincount(inv, weights=verts[:, axis], minlength=n_new) / counts

    new_faces = inv[faces]
    valid = (
        (new_faces[:, 0] != new_faces[:, 1])
        & (new_faces[:, 1] != new_faces[:, 2])
        & (new_faces[:, 2] != new_faces[:, 0])
    )
    new_faces = new_faces[valid]
    if len(new_faces) == 0:
        return mesh
    preview = trimesh.Trimesh(vertices=new_verts, faces=new_faces, process=False)
    preview.fix_normals()
    return preview


def _render_mesh_panel(
    ax: plt.Axes,
    mesh: trimesh.Trimesh,
    azim_deg: float,
    elev_deg: float,
    title: str,
    overhang_mode: bool = False,
    max_faces: int = 28000,
) -> None:
    ax.set_facecolor("#14171d")
    ax.set_aspect("equal")
    ax.axis("off")

    mesh = _simplify_for_preview(mesh, target_max_faces=max_faces)
    verts = mesh.vertices
    faces = mesh.faces
    normals = mesh.face_normals
    centroids = mesh.triangles_center

    center = mesh.bounding_box.centroid
    az = math.radians(azim_deg)
    el = math.radians(elev_deg)
    cam_dir = np.array([
        math.cos(el) * math.sin(az),
        -math.cos(el) * math.cos(az),
        math.sin(el),
    ])
    world_up = np.array([0.0, 0.0, 1.0])
    right = np.cross(world_up, cam_dir)
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0.0, 0.0])
    else:
        right /= np.linalg.norm(right)
    up = np.cross(cam_dir, right)
    up /= np.linalg.norm(up)

    facing = np.sum(normals * cam_dir, axis=-1)
    keep = facing > -0.05
    faces = faces[keep]
    normals = normals[keep]
    centroids = centroids[keep]

    pts = verts - center
    x2 = np.sum(pts * right, axis=-1)
    y2 = np.sum(pts * up, axis=-1)
    z_depth = np.sum((centroids - center) * cam_dir, axis=-1)

    order = np.argsort(z_depth)
    faces = faces[order]
    normals = normals[order]
    centroids = centroids[order]
    polys = np.stack([x2[faces], y2[faces]], axis=-1)

    key_light = 0.45 * right + 0.55 * up + 0.70 * cam_dir
    key_light /= np.linalg.norm(key_light)
    fill_light = -0.65 * right + 0.25 * up + 0.70 * cam_dir
    fill_light /= np.linalg.norm(fill_light)

    ndotl = np.clip(np.sum(normals * key_light, axis=-1), 0.0, 1.0)
    fill = np.clip(np.sum(normals * fill_light, axis=-1), 0.0, 1.0)
    shade = np.clip(0.22 + 0.62 * ndotl + 0.22 * fill, 0.0, 1.0)

    colors = np.zeros((len(faces), 4), dtype=np.float32)
    colors[:, 3] = 1.0
    if overhang_mode:
        nz = normals[:, 2]
        airborne = centroids[:, 2] > 0.8
        warn = airborne & (nz < -math.sin(math.radians(45.0)))
        crit = airborne & (nz < -math.sin(math.radians(60.0)))
        colors[:, 0] = 0.76 * shade
        colors[:, 1] = 0.79 * shade
        colors[:, 2] = 0.83 * shade
        colors[warn, 0] = np.clip(0.95 * (0.45 + 0.55 * shade[warn]), 0, 1)
        colors[warn, 1] = np.clip(0.62 * (0.45 + 0.55 * shade[warn]), 0, 1)
        colors[warn, 2] = 0.12
        colors[crit, 0] = np.clip(0.98 * (0.55 + 0.45 * shade[crit]), 0, 1)
        colors[crit, 1] = 0.16
        colors[crit, 2] = 0.20
    else:
        colors[:, 0] = 0.80 * shade
        colors[:, 1] = 0.82 * shade
        colors[:, 2] = 0.86 * shade

    coll = PolyCollection(polys, facecolors=colors, edgecolors="none", antialiaseds=False)
    ax.add_collection(coll)

    span = max(float(np.ptp(x2)), float(np.ptp(y2)), 10.0) * 0.58
    mx = 0.5 * (float(x2.min()) + float(x2.max()))
    my = 0.5 * (float(y2.min()) + float(y2.max()))
    ax.set_xlim(mx - span, mx + span)
    ax.set_ylim(my - span, my + span)
    ax.set_title(title, color="#e6edf3", fontsize=11, fontweight="bold", pad=8)


def render_qa_contact_sheet(
    figure_mesh: trimesh.Trimesh,
    hero_mesh: trimesh.Trimesh,
    report: dict[str, Any],
    model_name: str,
    out_path: Path,
) -> Path:
    fig, axes = plt.subplots(2, 3, figsize=(15, 10.5), facecolor="#0d1016")
    fig.subplots_adjust(left=0.02, right=0.98, top=0.91, bottom=0.10, wspace=0.05, hspace=0.12)

    views = [
        (axes[0, 0], figure_mesh, 0.0, 8.0, "01 FRONT", False),
        (axes[0, 1], figure_mesh, 90.0, 8.0, "02 RIGHT SIDE", False),
        (axes[0, 2], figure_mesh, 180.0, 8.0, "03 BACK", False),
        (axes[1, 0], figure_mesh, 270.0, 8.0, "04 LEFT SIDE", False),
        (axes[1, 1], hero_mesh, 35.0, 18.0, "05 HERO 3/4 + DISPLAY BASE", False),
        (axes[1, 2], figure_mesh, 25.0, -20.0, "06 A1 OVERHANG MAP (AMBER>45° / RED>60°)", True),
    ]
    for ax, m, az, el, title, ov in views:
        _render_mesh_panel(ax, m, az, el, title, overhang_mode=ov)

    dims = report["figure_dimensions_mm"]
    a1_badge = "PASS" if report["fits_bambu_a1_plate"] else "EXCEEDS 256mm!"
    wt_badge = "WATERTIGHT OK" if report["watertight"] else "NON-WATERTIGHT"
    fl = report["foot_leveling"]
    foot_badge = f"FEET Δ{fl['delta_mm']:.2f}mm ({'OK' if fl['level_ok'] else 'CHECK'})"

    fig.suptitle(
        f"CODE-TO-PRINT DFM QA SHEET  |  {model_name.upper()}  |  {report['printer'].upper()}",
        color="#f0f6fc",
        fontsize=13,
        fontweight="bold",
        y=0.965,
    )
    footer = (
        f"Size: {dims['x']} x {dims['y']} x {dims['z']} mm  |  A1 Plate: {a1_badge}  |  {wt_badge}  |  {foot_badge}  |  "
        f"{report['figure_triangles']:,} tris  |  Est. PLA: ~{report['estimated_pla_grams_with_base']}g  |  "
        f"Overhang >45°: {report['overhang_warn_percent_gt45deg']}% (>60°: {report['overhang_critical_percent_gt60deg']}%)"
    )
    fig.text(0.5, 0.035, footer, ha="center", va="center", color="#9fb1c6", fontsize=9.5, family="monospace")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"[qa] Rendered 6-view + overhang QA contact sheet -> {out_path}")
    return out_path


# ---------------------------------------------------------------------------
# Export Deliverables (.3mf, .stl, Smooth/Hard Video GLBs, Slicer Presets)
# ---------------------------------------------------------------------------

def export_video_glbs(
    figure_mesh: trimesh.Trimesh,
    base_mesh: trimesh.Trimesh | None,
    spec: dict[str, Any],
    model_name: str,
    out_dir: Path,
) -> dict[str, Path]:
    """
    Export Three.js-ready Y-up GLBs (1 unit = 100 mm, front facing +Z):
      - video_figure.glb: smooth vertex normals for sculptural clay + crease AO shader
      - video_base.glb:   hard unmerged CAD normals so 45-deg bevels catch crisp machined highlights
    """
    to_yup = trimesh.transformations.scale_matrix(0.01) @ trimesh.transformations.rotation_matrix(
        -math.pi / 2.0, [1, 0, 0]
    )

    fig_vid = figure_mesh.copy()
    fig_vid.apply_transform(to_yup)
    _ = fig_vid.vertex_normals  # ensure smooth vertex normals are computed & exported
    fig_glb = out_dir / "video_figure.glb"
    fig_vid.export(fig_glb)

    files: dict[str, Path] = {"video_figure_glb": fig_glb}

    has_base = base_mesh is not None
    bspec = spec["display_base"]
    base_h_mm = float(bspec.get("height_mm", 14.0)) if has_base else 0.0
    socket_d_mm = float(bspec.get("foot_socket_depth_mm", 2.2)) if has_base else 0.0
    seated_y = max(0.0, (base_h_mm - socket_d_mm) / 100.0) if has_base else 0.0

    if base_mesh is not None:
        base_vid = base_mesh.copy()
        base_vid.apply_transform(to_yup)
        base_vid.unmerge_vertices()  # hard-edge normals for crisp CNC bevel speculars!
        _ = base_vid.vertex_normals
        base_glb = out_dir / "video_base.glb"
        base_vid.export(base_glb)
        files["video_base_glb"] = base_glb

    meta = {
        "name": model_name,
        "height_mm": round(float(figure_mesh.extents[2]), 1),
        "dimensions_mm": [round(float(v), 1) for v in figure_mesh.extents],
        "triangles": int(len(figure_mesh.faces)),
        "has_base": has_base,
        "base_height_mm": base_h_mm,
        "foot_socket_depth_mm": socket_d_mm,
        "seated_y": round(seated_y, 4),
    }
    meta_path = out_dir / "video_meta.json"
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    files["video_meta_json"] = meta_path
    print(f"[video-glb] Exported smooth figure & hard-edge base GLBs + video_meta.json (seated_y={seated_y:.4f})")
    return files


def export_deliverables(
    figure_mesh: trimesh.Trimesh,
    base_mesh: trimesh.Trimesh | None,
    merged_mesh: trimesh.Trimesh | None,
    slug: str,
    out_dir: Path,
    copy_presets: bool = True,
) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, Path] = {}

    fig_stl = out_dir / f"{slug}_figure.stl"
    figure_mesh.export(fig_stl)
    files["figure_stl"] = fig_stl

    if base_mesh is not None and merged_mesh is not None:
        base_stl = out_dir / f"{slug}_base_socketed.stl"
        base_mesh.export(base_stl)
        files["base_stl"] = base_stl

        sep_scene = trimesh.Scene()
        sep_scene.add_geometry(figure_mesh, node_name=f"{slug}_figure", geom_name=f"{slug}_figure")
        base_shifted = base_mesh.copy()
        offset_y = float(figure_mesh.extents[1] * 0.5 + base_mesh.extents[1] * 0.5 + 14.0)
        base_shifted.apply_translation([0.0, offset_y, 0.0])
        sep_scene.add_geometry(base_shifted, node_name=f"{slug}_base", geom_name=f"{slug}_base")
        sep_3mf = out_dir / f"{slug}_separate_for_painting.3mf"
        sep_scene.export(sep_3mf)
        files["separate_3mf"] = sep_3mf

        merged_scene = trimesh.Scene()
        merged_scene.add_geometry(merged_mesh, node_name=f"{slug}_merged", geom_name=f"{slug}_merged")
        merged_3mf = out_dir / f"{slug}_merged_onepiece.3mf"
        merged_scene.export(merged_3mf)
        files["merged_3mf"] = merged_3mf
    else:
        fig_scene = trimesh.Scene()
        fig_scene.add_geometry(figure_mesh, node_name=f"{slug}_figure", geom_name=f"{slug}_figure")
        fig_3mf = out_dir / f"{slug}_figure.3mf"
        fig_scene.export(fig_3mf)
        files["figure_3mf"] = fig_3mf

    if copy_presets and TEMPLATES_DIR.exists():
        presets_out = out_dir / "slicer_presets"
        presets_out.mkdir(parents=True, exist_ok=True)
        for preset_name in (
            "bambu_a1_figurine_04mm_process.json",
            "bambu_a1_figurine_02mm_process.json",
            "bambu_x2d_figurine_04mm_dual_petg_support_process.json",
        ):
            src = TEMPLATES_DIR / preset_name
            if src.exists():
                dst = presets_out / preset_name
                shutil.copy2(src, dst)
                files[preset_name] = dst

    for k, p in files.items():
        print(f"[export] {k}: {p} ({p.stat().st_size / 1024:.1f} KB)")
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description="Code-to-Print 3D mastering, DFM audit & video-GLB exporter.")
    parser.add_argument("input", type=Path, help="Input 3D mesh (.glb/.gltf/.obj/.stl/.3mf)")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory")
    parser.add_argument("--name", type=str, default=None, help="Display model name (default: input stem)")
    parser.add_argument("--spec", type=Path, default=None, help="Optional project print_spec.json")
    parser.add_argument("--height", type=float, default=None, help="Target figure height in mm (default: 180)")
    parser.add_argument("--up-axis", choices=["auto", "y", "z"], default="auto")
    parser.add_argument("--rotate-z", type=float, default=0.0, help="Rotate around Z axis (degrees)")
    parser.add_argument("--base-style", choices=["octagonal", "circular", "none"], default="octagonal")
    parser.add_argument("--remesh", action="store_true", help="Force watertight voxel remesh")
    parser.add_argument("--reinforce-thin", action="store_true", help="Thicken delicate claws/fingers for 0.4mm nozzle")
    parser.add_argument("--no-auto-level", action="store_true", help="Disable automatic subtle Y-roll foot leveling")
    parser.add_argument("--no-copy-presets", action="store_true", help="Skip copying Bambu A1/X2D slicer presets")
    assembly_mode = parser.add_mutually_exclusive_group()
    assembly_mode.add_argument("--assembly-adaptive", action="store_true",
                               help="Choose joints using the V4 balanced profile")
    assembly_mode.add_argument("--assembly-articulate", action="store_true",
                               help="Plan and verify articulated joints after mastering")
    assembly_mode.add_argument("--assembly-auto", action="store_true",
                               help="Automatically plan and split an upright figurine after mastering")
    assembly_mode.add_argument("--assembly-plan", type=Path,
                               help="Also split the final millimetre figure STL using a fixed or articulated plan")
    args = parser.parse_args()
    if (args.assembly_plan and not args.assembly_plan.is_file()) or (
            (args.assembly_auto or args.assembly_adaptive or args.assembly_articulate or args.assembly_plan) and (args.out_dir / "assembly").exists()):
        parser.error("check plan path and choose an output path with no assembly/ yet")

    spec = dict(DEFAULT_SPEC)
    if args.spec and args.spec.exists():
        spec = _deep_merge(spec, json.loads(args.spec.read_text(encoding="utf-8")))

    model_name = args.name or args.input.stem.replace("_", " ").strip()
    slug = _slugify(model_name)
    target_h = float(args.height or spec["geometry"]["target_height_mm"])

    print(f"[load] Loading {args.input} as '{model_name}' (target height={target_h:.1f} mm)...")
    raw = keep_largest_components(load_any_mesh(args.input))
    mesh = orient_and_scale(raw, args.input, target_h, up_axis=args.up_axis, rotate_z_deg=args.rotate_z)
    if not args.no_auto_level:
        mesh = auto_level_feet(mesh, target_h)

    figure_mesh, figure_mani, was_remeshed = ensure_printable_manifold(
        mesh, spec, force_remesh=args.remesh, reinforce_thin=args.reinforce_thin
    )

    base_mesh: trimesh.Trimesh | None = None
    merged_mesh: trimesh.Trimesh | None = None
    if args.base_style != "none" and spec["display_base"].get("enabled", True):
        base_mesh, _, merged_mesh = build_display_base(figure_mesh, figure_mani, spec, style=args.base_style)

    report = run_dfm_audit(figure_mesh, base_mesh, spec, was_remeshed)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.out_dir / "dfm_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[dfm] Saved DFM report -> {report_path}")

    render_qa_contact_sheet(
        figure_mesh,
        merged_mesh if merged_mesh is not None else figure_mesh,
        report,
        model_name,
        args.out_dir / "qa_contact_sheet.png",
    )
    files = export_deliverables(
        figure_mesh,
        base_mesh,
        merged_mesh,
        slug,
        args.out_dir,
        copy_presets=not args.no_copy_presets,
    )
    export_video_glbs(figure_mesh, base_mesh, spec, model_name, args.out_dir)
    if args.assembly_plan or args.assembly_auto or args.assembly_adaptive or args.assembly_articulate:
        from split_for_print import run
        try:
            run(files["figure_stl"], args.assembly_plan, args.out_dir / "assembly",
                spec["printer"]["build_volume_mm"], auto=args.assembly_auto, articulate=args.assembly_articulate,
                adaptive=args.assembly_adaptive)
        except (ValueError, OSError, RuntimeError) as err:
            parser.error(f"assembly failed (whole figure retained): {err}")
    print("[done] Code-to-Print 3D mastering complete!")


if __name__ == "__main__":
    main()
