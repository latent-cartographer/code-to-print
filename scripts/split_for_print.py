#!/usr/bin/env python3
"""Split a mastered, Z-up millimetre STL into fixed-joint parts, preserving scale."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from itertools import combinations
from pathlib import Path
import tempfile

import manifold3d as md
import numpy as np
import trimesh as tm

from assembly_geometry import build, require, vector, volume
from assembly_landmarks import DEFAULT, REGIONS


def orient(solid, rotation, pin_axis):
    """Return a print mesh centred in XY on Z=0 and its model-to-STL affine."""
    buf = solid.to_mesh()
    mesh = tm.Trimesh(buf.vert_properties[:, :3], buf.tri_verts, process=False)
    if rotation is not None:
        angles = vector(rotation, 3, "print rotation")
        transform = tm.transformations.euler_matrix(*np.radians(angles), axes="sxyz")
    elif pin_axis is not None:
        transform = tm.geometry.align_vectors(pin_axis, [0, 0, 1])
    else:
        transform = np.eye(4)
    mesh.apply_transform(transform)
    offset = -mesh.bounds.mean(axis=0)
    offset[2] = -mesh.bounds[0, 2]
    mesh.apply_translation(offset)
    transform[:3, 3] = offset
    return mesh, transform


def pack(meshes, bed, gap=12.0, margin=8.0):
    """Shelf packing. Keep independent objects, starting a new plate on overflow."""
    width, depth, height = vector(bed, 3, "build_volume_mm")
    placements = {}
    page = 1
    x = y = margin
    row = 0
    for name in sorted(meshes, key=lambda n: -meshes[n].extents[1]):
        mesh = meshes[name]
        sx, sy, sz = mesh.extents
        require(sx <= width - 2*margin and sy <= depth - 2*margin and sz <= height,
                f"{name} exceeds the bed with {margin:g} mm XY margins, rotate or split again")
        if x + sx > width - margin:
            x, y, row = margin, y + row + gap, 0
        if y + sy > depth - margin:
            x = y = margin
            page, row = page + 1, 0
        placements[name] = (page, np.array([x, y, 0.0]) - mesh.bounds[0])
        x += sx + gap
        row = max(row, sy)
    return placements


def guides(report, out):
    labels = {"peg": "圆榫", "d_peg": "D 形防转榫", "dowel": "独立定位销", "magnet": "磁吸孔"}
    lines = ["# 分件与装配", "", "尺寸单位为 mm。保持 100% 缩放。每盘 3MF 已含对应的 STL，二选一打印。",
             "排版只考虑零件包围盒。切片前检查支撑、悬空面、热床边界和孔口。先试配，再粘接。", "",
             "| 盘号 | 零件 | XYZ 尺寸 | 平面贴床面积 mm² |", "|---|---|---|---|"]
    for name, part in report["parts"].items():
        size = " × ".join(f"{x:.2f}" for x in part["size_mm"])
        area = part["bed_contact_mm2"]
        contact = f"{area:.2f}" if area > 0 else "无平面贴床，调整朝向或加支撑"
        lines.append(f'| {part["plate"]} | `{name}` | {size} | {contact} |')
    lines += ["", "## 组装顺序", ""]
    for i, c in enumerate(reversed(report["cuts"]), 1):
        lines += [f'### {i}. 将 `{c["child"]}` 装到 `{c["parent"]}`', ""]
        for j in c["joints"]:
            kind = j["type"]
            desc = f'{labels[kind]} · Ø{j["diameter_mm"]:g} × {j.get("pin_length_mm", j["depth_mm"]):g}'
            if kind == "magnet":
                desc += "，另备两枚磁铁。确认相吸后分别固定，避免突出。小磁铁请远离儿童。"
            elif kind == "dowel":
                desc += f'，先将 `{j["pin"]}` 插入一半。'
            else:
                desc += f'，凸榫位于 `{c[j["peg_on"]]}`。'
            lines.append(f'- {desc}孔径 {j["socket_diameter_mm"]:g}，孔深 {j["socket_depth_mm"]:g}。')
        lines.append("")
    lines.append("检查范围为数字模型的水密性、接口周边余量和直线插入采样。实物松紧、强度与支撑仍需试印确认。")
    (out / "assembly.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def save_plates(meshes, placements, out):
    for page in sorted({p for p, _ in placements.values()}):
        scene = tm.Scene()
        for name, (p, delta) in placements.items():
            if page == p:
                scene.add_geometry(meshes[name], node_name=name, geom_name=name,
                                   transform=tm.transformations.translation_matrix(delta))
        path = out / f"plate_{page:02}.3mf"
        scene.export(path)
        loaded = tm.load_scene(path)
        require(len(loaded.graph.nodes_geometry) == len(scene.geometry), "3MF object count changed")
        for node in loaded.graph.nodes_geometry:
            matrix, key = loaded.graph[node]
            part = loaded.geometry[key].copy().apply_transform(matrix)
            require(key in scene.geometry and part.is_volume and len(part.faces) == len(meshes[key].faces)
                    and np.isclose(part.volume, meshes[key].volume, rtol=2e-5, atol=1e-4)
                    and np.allclose(part.bounds, meshes[key].bounds + placements[key][1], atol=1e-4, rtol=0),
                    f"{key}: invalid 3MF round trip")


def reassemble(meshes, parts, original):
    """Validate the actual float32 STL round trip, including all non-adjacent pairs."""
    restored = {}
    for name, mesh in meshes.items():
        inverse = np.linalg.inv(parts[name]["model_to_stl"])
        points = tm.transform_points(mesh.vertices, inverse)
        solid = md.Manifold(md.Mesh64(np.ascontiguousarray(points, dtype=np.float64),
                                      np.ascontiguousarray(mesh.faces, dtype=np.uint64)))
        require(volume(solid) > 0, f"{name}: invalid inverse transform")
        restored[name] = solid
    bounds = np.array([s.bounding_box() for s in restored.values()])
    actual = np.r_[bounds[:, :3].min(0), bounds[:, 3:].max(0)]
    delta = float(np.max(abs(actual-original.bounding_box())))
    require(delta < .001, "reassembled bounds changed by at least 0.001 mm")
    # Independently rounded oblique faces can contribute tiny positive volumes.
    tolerance = .001
    worst, count = 0., 0
    for a, b in combinations(restored, 2):
        overlap = volume(restored[a] ^ restored[b])
        require(overlap < tolerance, f"{a} and {b} overlap by {overlap:.5g} mm³ after STL export")
        worst = max(worst, overlap)
        count += 1
    return dict(pairs=count, max_overlap_mm3=worst, tolerance_mm3=tolerance,
                max_bounds_error_mm=delta, size_mm=(actual[3:]-actual[:3]).tolist())


def export(assembly, plan, out, bed, source_hash, *, original=None):
    rotations = plan.get("print_rotations_deg", {})
    require(isinstance(rotations, dict) and rotations.keys() <= assembly.parts.keys()
            and all(v is not None for v in rotations.values()),
            "print_rotations_deg must map existing part IDs to [X,Y,Z]")
    meshes, parts = {}, {}
    for name, solid in assembly.parts.items():
        mesh, transform = orient(solid, rotations.get(name), assembly.pin_axes.get(name))
        path = out / f"{name}.stl"
        mesh.export(path)
        actual = tm.load_mesh(path)
        require(actual.is_volume and actual.body_count == 1
                and np.isclose(actual.volume, solid.volume(), rtol=2e-5, atol=1e-4),
                f"{name}: STL is not one closed solid at float32 precision")
        meshes[name] = actual
        on_bed = actual.triangles[:, :, 2].max(axis=1) < 0.001
        airborne = actual.triangles_center[:, 2] > 0.8
        steep = actual.face_normals[:, 2] < -np.sin(np.radians(45))
        parts[name] = dict(size_mm=actual.extents.tolist(), triangles=len(actual.faces),
                           volume_mm3=float(actual.volume), watertight=bool(actual.is_watertight),
                           bed_contact_mm2=round(float(actual.area_faces[on_bed].sum()), 3),
                           overhang_gt45_pct=round(float(actual.area_faces[airborne & steep].sum()
                                                         / actual.area * 100), 3),
                           model_to_stl=transform.tolist())
    placements = pack(meshes, bed)
    for name, (page, delta) in placements.items():
        parts[name].update(plate=page, stl_to_plate_mm=delta.tolist())
    save_plates(meshes, placements, out)
    report = dict(version=1, source_sha256=source_hash, build_volume_mm=bed, parts=parts,
                  cuts=assembly.cuts, assembly_order=[c["child"] for c in reversed(assembly.cuts)],
                  checks="Sampled straight insertion only. No physical fit or strength test.")
    if original is not None:
        report["reassembly"] = reassemble(meshes, parts, original)
        report["checks"] = "Sampled insertion and reassembled STL bounds and overlaps. No physical fit test."
    for filename, data in [("plan.json", plan), ("assembly.json", report)]:
        (out / filename).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    from assembly_preview import render
    render(assembly, out, auto=original is not None)
    guides(report, out)
    return report


def run(source, plan_path, dest, bed=None, *, auto=False, regions=DEFAULT, wall=1.2,
        magnetic=False, preview=False):
    """Take the exported figure STL as the sole authority on coordinates and scale."""
    dest = Path(dest)
    require(auto == (plan_path is None), "choose a manual plan or automatic planning")
    require(not auto or source is not None, "automatic planning needs an upright STL")
    require(auto or not preview, "preview requires auto")
    bed = list(bed) if bed is not None else [256, 256, 256]
    require(not dest.exists(), f"{dest} already exists, choose a new output directory")
    if source is None:
        mesh = tm.creation.box(extents=[54, 14, 18]).apply_translation([0, 0, 9])
        source_bytes = mesh.export(file_type="stl")
    else:
        source = Path(source)
        require(source.suffix.lower() == ".stl", "use the Z-up millimetre figure STL from Stage 4")
        source_bytes = source.read_bytes()
        mesh = tm.load_mesh(io.BytesIO(source_bytes), file_type="stl")
    require(mesh.is_volume, "input must be a watertight, oriented STL with positive volume")
    solid = md.Manifold(md.Mesh(np.ascontiguousarray(mesh.vertices, dtype=np.float32),
                                np.ascontiguousarray(mesh.faces, dtype=np.uint32)))
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    if auto:
        from assembly_planner import propose
        assembly, plan, analysis = propose(solid, bed, regions=regions, wall=wall, magnetic=magnetic)
        analysis.update(source_sha256=source_hash, build_volume_mm=bed)
    else:
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
        assembly = build(solid, plan)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".assembly-") as stage:
        out = Path(stage)
        if preview:
            (out / "plan.json").write_text(json.dumps(plan, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            report = analysis
        else:
            report = export(assembly, plan, out, bed, source_hash, original=solid if auto else None)
            if auto:
                analysis["reassembly"] = report["reassembly"]
        if auto:
            from assembly_review import review
            review(assembly, analysis, out)
        out.rename(dest)
    print(f"[assembly] {len(assembly.parts)} parts, {len(assembly.cuts)} cuts -> {dest}")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", nargs="?", type=Path, help="Single solid STL, millimetres, Z up")
    cli.add_argument("--coupon", action="store_true", help="Use a built-in 54 x 14 x 18 mm fit block")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--plan", type=Path, help="Fixed-joint plan (JSON v1)")
    mode.add_argument("--auto", action="store_true", help="Plan fixed joints on an upright figurine")
    cli.add_argument("--regions", nargs="+", choices=REGIONS, help="Default: waist neck wrists")
    cli.add_argument("--min-wall-mm", type=float, help="Automatic mode stock reserve (default 1.2)")
    cli.add_argument("--magnet-hands", action="store_true", help="Use 3 x 2 mm magnets at accepted wrists")
    cli.add_argument("--preview", action="store_true", help="Review automatic plan without printing files")
    cli.add_argument("--out-dir", type=Path, required=True, help="New assembly directory")
    cli.add_argument("--bed-mm", type=float, nargs=3, metavar=("X", "Y", "Z"))
    args = cli.parse_args()
    if not args.auto and (args.preview or args.regions or args.min_wall_mm is not None or args.magnet_hands):
        cli.error("automatic planning options require --auto")
    if args.coupon and args.auto:
        cli.error("--coupon cannot be used with --auto")
    if args.coupon:
        if args.input:
            cli.error("--coupon replaces the input STL")
        args.plan = args.plan or Path(__file__).resolve().parents[1] / "templates/assembly_coupon.json"
    elif not args.input or not (args.plan or args.auto):
        cli.error("supply INPUT.stl with --auto or --plan, or use --coupon")
    try:
        run(args.input, args.plan, args.out_dir, args.bed_mm, auto=args.auto, regions=args.regions or DEFAULT,
            wall=1.2 if args.min_wall_mm is None else args.min_wall_mm,
            magnetic=args.magnet_hands, preview=args.preview)
    except (ValueError, OSError, RuntimeError) as err:
        cli.error(str(err))


if __name__ == "__main__":
    main()
