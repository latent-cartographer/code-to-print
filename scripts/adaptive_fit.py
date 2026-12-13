"""Make one upright pair of print coupons per distinct V4 moving interface."""
from __future__ import annotations

import io
import math
import sys

import manifold3d as md
import numpy as np
import trimesh as tm

from articulated_build import build_motion
from assembly_geometry import require, vector
from split_for_print import orient, pack, reassemble, save_plates


# Collapse explicit and implicit defaults before building the test pairs.
DEFAULTS = {
    "ball": dict(diameter_mm=6, radial_clearance_mm=.18, retention_mm=.12, relief_deg=17),
    "swivel": dict(diameter_mm=5, radial_clearance_mm=.18, retention_mm=.12),
    "hinge": dict(bore_mm=2.4, side_gap_mm=.25),
}
LABELS = {"ball": "球关节", "swivel": "防脱转轴", "hinge": "铰链"}
MARGIN = 8.
PAIR_GAP = 4.


def _groups(plan):
    groups = {}
    for cut in plan["cuts"]:
        joint = cut["joints"][0]
        kind = joint["type"]
        if kind in DEFAULTS:
            options = {**DEFAULTS[kind], **joint.get("options", {})}
            key = kind, tuple(sorted(options.items())), plan.get("min_wall_mm", 1.2)
            groups.setdefault(key, []).append(f'`{cut["parent"]}` → `{cut["child"]}`')
    return groups


def _coupon(kind, opts, wall):
    # Allow room for the socket, flex moat and outer wall. The height
    # accommodates the pocket floor while leaving a short grip on each end.
    width, height = 12, 20
    if kind != "hinge":
        radius = opts["diameter_mm"] / 2
        moat = max(1.2, wall) + .65 if kind == "ball" else 0
        width = max(10, math.ceil(2 * (radius + opts["radial_clearance_mm"] + moat + wall + .15)))
        height = 2 * max(10, math.ceil(radius + wall + 5))
    block = md.Manifold.cube([width, width, height], center=True)
    if kind == "ball" and width / math.sqrt(2) > 4.6 * radius:
        # Very thick walls on a small ball can put just the four corners
        # outside the builder's local relief envelope.
        block ^= md.Manifold.cylinder(height + 2, 4.55 * radius, circular_segments=96, center=True)
    cut = dict(parent="body", child="tip", origin_mm=[0, 0, 0], normal=[0, 0, 1],
               x_axis=[1, 0, 0], joints=[dict(type=kind, options=opts)])
    plan = dict(version=4, min_wall_mm=wall, cuts=[cut])
    # Ignore orientation advice for coupons. Check the actual paired footprint
    # against the user's bed after orienting both external flats downward.
    envelope = math.hypot(width, width, height) + 2 * MARGIN
    assembly, _, _ = build_motion(block, plan, [envelope] * 3)
    meshes, transforms, files = {}, {}, {}
    for name, rotation in (("body", [0, 0, 0]), ("tip", [180, 0, 0])):
        solid = assembly.parts[name]
        mesh, matrix = orient(solid, rotation, None)
        files[name] = mesh.export(file_type="stl")
        actual = tm.load_mesh(io.BytesIO(files[name]), file_type="stl")
        require(actual.is_volume and actual.body_count == 1
                and np.isclose(actual.volume, solid.volume(), rtol=2e-5, atol=1e-4),
                f"{kind} coupon: invalid {name} STL")
        meshes[name] = actual
        transforms[name] = dict(model_to_stl=matrix)
    reassemble(meshes, transforms, block)
    return assembly.cuts[0]["joints"][0], meshes, files


def _dimensions(info):
    if info["type"] == "hinge":
        return (f'轴孔 Ø{info["bore_mm"]:g}，叉宽 {info["fork_width_mm"]:g}，'
                f'舌片厚 {info["tongue_mm"]:g}，单侧间隙 {info["side_gap_mm"]:g}。')
    if info["type"] == "ball":
        head = f'球头 Ø{info["diameter_mm"]:g}，颈杆 Ø{info["stem_diameter_mm"]:g}，让位角 {info["relief_deg"]:g}°'
    else:
        head = f'轴头 Ø{info["diameter_mm"]:g}，轴杆 Ø{info["shaft_diameter_mm"]:g}'
    return (f'{head}，孔口 Ø{info["mouth_diameter_mm"]:g}，孔深 {info["socket_depth_mm"]:.2f}，'
            f'径向间隙 {info["radial_clearance_mm"]:g}，单侧扣量 {info["retention_mm"]:g}。')


def export_fit(plan, bed, out):
    """Write only selected V4 interfaces. An oversized pair cannot suppress the main kit."""
    groups = _groups(plan)
    if not groups:
        return
    folder = out / "fit"
    folder.mkdir()
    usable = vector(bed, 3, "build_volume_mm") - [2 * MARGIN, 2 * MARGIN, 0]
    boxes, offsets, meshes, sections = {}, {}, {}, {}
    for index, ((kind, options, wall), positions) in enumerate(groups.items(), 1):
        key = f"fit_{index:02}_{kind}"
        info, parts, files = _coupon(kind, dict(options), wall)
        section = sections[key] = [f"## {index:02} · {LABELS[kind]}", "",
                                   "对应部位为 " + "、".join(positions) + "。", "",
                                   f"最小壁厚设定 {wall:g} mm。{_dimensions(info)}", ""]
        # Pack bounding boxes of whole pairs. Prefer left/right neighbours,
        # then try front/back on narrow beds. Never split a pair across plates.
        base, tip = parts["body"], parts["tip"]
        for axis in (0, 1):
            offset = np.zeros(3)
            offset[axis] = base.extents[axis] + PAIR_GAP
            size = np.maximum(base.extents, tip.extents + offset)
            if np.all(size <= usable):
                break
        else:
            warning = (f"热床空间不足，跳过 {key}。成对试片含边距至少需要 "
                       f"{size[0]+2*MARGIN:g} × {size[1]+2*MARGIN:g} × {size[2]:g} mm，XY 可互换。")
            section.extend([warning, ""])
            print(f"[fit] {warning}", file=sys.stderr)
            continue
        boxes[key] = tm.creation.box(extents=size).apply_translation(size / 2)
        offsets[key] = {}
        for name, delta in (("body", np.zeros(3)), ("tip", offset)):
            part = f"{key}_{name}"
            meshes[part] = parts[name]
            offsets[key][part] = delta - parts[name].bounds[0]
            (folder / f"{part}.stl").write_bytes(files[name])
        section.extend([f"`{key}_body` 对应父件，`{key}_tip` 对应子件。",
                        "两件沿 X 相邻，父件位于较小的 X 坐标。" if axis == 0 else
                        "两件沿 Y 相邻，父件位于较小的 Y 坐标。", ""])
        if info["hardware"]:
            section.extend([info["hardware"].rstrip("。") + "。", ""])
        section.extend([info["assembly_note"], ""])

    placements = {}
    for key, (page, start) in pack(boxes, bed, gap=8., margin=MARGIN).items():
        sections[key].insert(2, f"打印盘 `plate_{page:02}.3mf`。")
        for name, delta in offsets[key].items():
            placements[name] = (page, start + delta)
    save_plates(meshes, placements, folder)
    lines = ["# 活动关节试配", "",
             "尺寸单位为 mm。每种配合打印一对，先用与主体相同的材料、喷嘴和层高，保持 100% 缩放。",
             "3MF 已含对应 STL，二选一打印。两件平端贴床，关节朝上。切片时检查悬空面，避免支撑堵住槽口。",
             "试片用于检查松紧和装配。主体朝向、受力和活动范围仍须单独验证。", ""]
    for section in sections.values():
        lines.extend(section)
    (folder / "fit.md").write_text("\n".join(lines), encoding="utf-8")
