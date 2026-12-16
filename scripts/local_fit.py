"""Manufacturing witnesses cut directly from the oriented, printable STLs.

The cutter is aligned to the *bed*, with extra material around each protected
feature. The only transformation after the cut is translation. A witness does
not certify strength, the original support strategy, or print-height effects.
"""
from __future__ import annotations

from hashlib import sha256
import io
from pathlib import Path

import manifold3d as md
import numpy as np
import trimesh as tm

from assembly_geometry import Solid, frame, require, volume

LABELS = {"ball": "球关节", "swivel": "转轴", "hinge": "铰链"}
ROLES = {"ball": ("球头", "球窝"), "swivel": ("轴头", "盲孔"), "hinge": ("叉耳", "舌片")}


def as_solid(mesh):
    return Solid(md.Mesh64(np.ascontiguousarray(mesh.vertices, dtype=np.float64),
                           np.ascontiguousarray(mesh.faces, dtype=np.uint64)))


def _protected_box(j, parent):
    """Enclose the ball/stem, socket + petal moat, shaft, or both hinge ears."""
    if j["type"] == "hinge":
        radius = j["ear_diameter_mm"]/2
        return np.array([j["fork_width_mm"]/2, radius, radius + 2.]), 0.
    r = j["diameter_mm"]/2
    wall = j["min_wall_mm"]
    if parent:
        # The ball's supporting root begins below the sculpted relief.
        lower = -max(1.85, r-j.get("center_offset_mm", 0.)+.75)-wall
        upper = j["depth_mm"]
        radius = r + wall
    else:
        moat = max(1.2, wall)+.65 if j["type"] == "ball" else 0.
        radius = j["socket_diameter_mm"]/2 + moat + wall
        lower, upper = 0., j["socket_depth_mm"]+wall
    return np.array([radius, radius, (upper-lower)/2]), (lower+upper)/2


def _stl_round_trip(piece):
    bounds = np.array(piece.bounding_box()).reshape(2, 3)
    delta = -bounds.mean(axis=0)
    delta[2] = -bounds[0, 2]
    raw = piece.translate(delta).to_mesh()
    mesh = tm.Trimesh(raw.vert_properties[:, :3], raw.tri_verts, process=False)
    payload = mesh.export(file_type="stl")
    actual = tm.load_mesh(io.BytesIO(payload), file_type="stl")
    # At float32 precision two vertices of an oblique sliver may coincide.
    f = actual.faces
    good = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 2] != f[:, 0])
    if not good.all():
        actual.update_faces(good)
        actual.remove_unreferenced_vertices()
        payload = actual.export(file_type="stl")
        actual = tm.load_mesh(io.BytesIO(payload), file_type="stl")
    require(actual.is_volume and actual.body_count == 1 and
            np.allclose(actual.bounds, bounds+delta, rtol=0, atol=1e-4) and
            np.isclose(actual.volume, volume(piece), rtol=2e-5, atol=.0001),
            "局部试件 STL 回读未通过")
    return payload, actual, delta


def _sample(source, transform, cut, parent):
    joint = cut["joints"][0]
    pose = np.eye(4)
    pose[:3, :3] = frame(cut)
    pose[:3, 3] = cut["origin_mm"]
    local = np.array(transform) @ pose
    origin, basis = local[:3, 3], local[:3, :3]
    half, offset = _protected_box(joint, parent)
    center = origin + offset * basis[:, 2]
    half_print = np.abs(basis) @ half
    # Keep all material in the protected box and a grip beyond the cut-off.
    core = Solid.cube(2*half, center=True).translate([0, 0, offset]).transform(local[:3])
    required = source ^ core
    core_volume = volume(required)
    require(core_volume > .01, "局部保护区内无接头实体")
    for pad in (2.5, 4.5, 7.):
        box = Solid.cube(2*(half_print+pad), center=True).translate(center)
        sample = source ^ box
        require(volume(sample) > .01, "空截取")
        pieces = sample.decompose()
        if len(pieces) == 1:
            piece = pieces[0]
            break
        # A nearby limb must not turn into a loose shard on this plate.
        # If both hinge ears don't share a root yet, enlarge the crop.
        near = [part for part in pieces if volume(part ^ core) > 1e-5]
        if len(near) == 1:
            piece = near[0]
            break
    else:
        raise ValueError("接头截取后有多个独立实体，请改用正式件")
    payload, actual, delta = _stl_round_trip(piece)
    # Test the saved STL in source coordinates. Full volume alone cannot
    # distinguish a missing petal from material elsewhere on the mesh.
    restored = as_solid(actual).translate(-delta)
    loss = volume(required - restored)
    added = volume((restored ^ core) - required)
    require(loss+added <= max(.001, core_volume*2e-5), "接头保护区几何回读偏差超限")
    axis = basis[:, 0] if joint["type"] == "hinge" else basis[:, 2] * (1 if parent else -1)
    z_verts = actual.triangles[:, :, 2]
    bed = float(actual.area_faces[z_verts.max(axis=1) < .001].sum())
    down = (actual.face_normals[:, 2] < -np.sqrt(.5)) & (z_verts.mean(axis=1) > .8)
    details = dict(original_part=cut["parent" if parent else "child"],
                   role=ROLES[joint["type"]][0 if parent else 1],
                   axis_stl=axis.round(8).tolist(),
                   angle_from_up_deg=round(float(np.degrees(np.arccos(np.clip(axis[2], -1., 1.)))), 3),
                   source_to_sample_translation_mm=delta.tolist(),
                   original_reference_z_mm=round(float(origin[2]), 5),
                   sample_reference_z_mm=round(float(origin[2]+delta[2]), 5),
                   crop_padding_mm=pad, protected_mm3=round(core_volume, 6),
                   protected_difference_mm3=round(loss+added, 8),
                   removed_fragments=len(pieces)-1, size_mm=actual.extents.round(5).tolist(),
                   bed_contact_mm2=round(bed, 4),
                   overhang_gt45_mm2=round(float(actual.area_faces[down].sum()), 4),
                   stl_sha256=sha256(payload).hexdigest())
    return payload, actual, details


def export_local(out, assembly, meshes, *, combined=False):
    from split_for_print import pack, save_plates
    bed = assembly["build_volume_mm"]
    targets = [c for c in assembly["cuts"] if c["joints"][0]["type"] in LABELS]
    coupons, solids, pairs, skipped = {}, {}, [], []
    report = dict(pairs=pairs, skipped=skipped, plate_count=0, part_count=0, plates=[])
    if not targets:
        return report
    folder = Path(out)/"local_fit"
    folder.mkdir()
    for i, cut in enumerate(targets, 1):
        joint = cut["joints"][0]
        prefix = f'local_{i:02d}_{joint["type"]}'
        parts = {}
        try:
            for side in ("parent", "child"):
                name = cut[side]
                if name not in solids:
                    solids[name] = as_solid(meshes[name])
                part = assembly["parts"][name]
                item = _sample(solids[name], part["model_to_stl"], cut, side == "parent")
                item[2]["source_stl_sha256"] = sha256((Path(out)/f"{name}.stl").read_bytes()).hexdigest()
                parts[prefix+"_"+side] = item
            pack({k: v[1] for k, v in parts.items()}, bed)
        except ValueError as err:
            skipped.append(dict(child=cut["child"], reason=str(err)))
            continue
        pairs.append(dict(child=cut["child"], type=joint["type"], hardware=joint["hardware"],
                          assembly_note=joint["assembly_note"], parts={k: v[2] for k, v in parts.items()}))
        for key, (payload, mesh, _) in parts.items():
            (folder / f"{key}.stl").write_bytes(payload)
            coupons[key] = mesh
    if combined:
        # Placement, orientation and per-object heights are derived from the native project later.
        report.update(part_count=len(coupons), combined=True)
        _guide(folder, report)
        return report
    placements = pack(coupons, bed)
    save_plates(coupons, placements, folder)
    for pair in pairs:
        for key, part in pair["parts"].items():
            page, translation = placements[key]
            part.update(plate=page, stl_to_plate_mm=translation.tolist())
    report["plates"] = [str(p.relative_to(out)) for p in sorted(folder.glob("plate_*.3mf"))]
    report.update(plate_count=len(report["plates"]), part_count=len(coupons))
    _guide(folder, report)
    return report


def _guide(folder, report):
    lines = ["# 同向局部试配", "",
             "先用通用试件筛尺寸，再按这里的部位逐对验证。不要把此目录的局部件混入正式模型。",
             "从正式 STL 直接截取并平移，保留打印朝向，不旋转、不缩放。单件 STL 与 3MF 二选一。",
             "接头参考点是切面原点或铰链轴心。角度相对打印机 +Z，球窝和转轴孔按开口朝向计算，铰链按螺钉插入方向计算。",
             "截短会改变力臂、打印高度、散热、支撑边界和局部刚度。另行检查首层与支撑，不把局部结果直接当作正式持姿实测。",
             "逐层检查开口、悬空面、孔槽和支撑可移除性。记录实际耗材、喷嘴、层高、方向及清理情况。",
             "平面贴床值取三顶点距床都小于 0.001 mm 的面片，实际首层查看切片器。", ""]
    if report.get('combined'):
        lines += ["本次与通用试片同盘。按 [A1 试配盘](../../plates/A1-v4.3-samples.3mf) 的对象名查找。", ""]
    for i, pair in enumerate(report["pairs"], 1):
        lines += [f'## {i} · {pair["child"]} · {LABELS[pair["type"]]}', "",
                  "| 文件 | 试件 | 取自 | +Z 夹角 | 原件→试件参考高 mm | 平面贴床 mm² |",
                  "|---|---|---|---|---|---|"]
        for key, part in pair["parts"].items():
            file = 'A1-v4.3-samples.3mf' if report.get('combined') else f'plate_{part["plate"]:02d}.3mf'
            lines.append(f'| {file} | {key}（{part["role"]}） | {part["original_part"]} '
                         f'| {part["angle_from_up_deg"]:g}° | {part["original_reference_z_mm"]:.2f} → '
                         f'{part["sample_reference_z_mm"]:.2f} | {part["bed_contact_mm2"]:.2f} |')
        lines += ["", pair["hardware"], pair["assembly_note"], ""]
    for row in report["skipped"]:
        lines.append(f'- 未导出 {row["child"]}，需人工复核。{row["reason"]}')
    (folder/"fit.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
