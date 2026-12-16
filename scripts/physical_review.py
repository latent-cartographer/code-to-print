"""Read back print-oriented STLs for V4.3 fit witnesses and a two-foot stance screen."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import trimesh as tm
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import ConvexHull, QhullError

from assembly_geometry import require
from local_fit import as_solid, export_local

STANCES = {"biped": "双脚站立", "stand": "支架展示", "handheld": "手持摆姿"}
BANDS = (.05, .10, .20, .40, .80)
STATUS = {"unknown": "足部识别或支撑面不足", "outside": "重心投影在外",
          "insufficient_contact": "未同时双脚接触", "sensitive": "接触带敏感",
          "within": "重心投影在内", "not_applicable": "不要求独立站立"}


def support_margin(points, projected):
    """Nearest edge of a convex support polygon. Positive is inside."""
    if len(points) < 3:
        return None
    try:
        hull = ConvexHull(points)
    except QhullError:
        return None
    inside = np.max(hull.equations[:, :2] @ projected + hull.equations[:, 2]) <= 1e-8
    start = points[hull.vertices]
    direction = np.roll(start, -1, axis=0)-start
    t = ((projected-start)*direction).sum(axis=1) / (direction*direction).sum(axis=1)
    nearest = start + np.clip(t, 0., 1.)[:, None] * direction
    distance = np.min(np.linalg.norm(nearest-projected, axis=1))
    return round(float(distance if inside else -distance), 5)


def print_screen(meshes):
    """Geometry proxies on bed-oriented meshes, not toolpaths or support mass."""
    parts, outside, unknown, tiny = {}, [], [], []
    for name, mesh in meshes.items():
        solid = as_solid(mesh)
        require(abs(mesh.bounds[0, 2]) < .001, f"{name}: mesh must rest on the print plane")
        contact = mesh.area_faces[mesh.triangles[:, :, 2].max(1) < .001].sum()
        steep = (mesh.face_normals[:, 2] < -np.sqrt(.5)) & (mesh.triangles_center[:, 2] > .8)
        rows = []
        for z in (.06, .10, .15, .20):
            sec = solid.slice(z)
            paths = sec.to_polygons()
            margin = support_margin(np.vstack(paths), mesh.center_mass[:2]) if paths else None
            rows.append(dict(z_mm=z, area_mm2=round(sec.area(), 5), islands=len(sec.decompose()),
                             margin_mm=margin))
        if rows[1]["margin_mm"] is None:
            unknown.append(name)
        elif rows[1]["margin_mm"] < 0:
            outside.append(name)
        if contact < 1:
            tiny.append(name)
        parts[name] = dict(sections=rows, flat_mm2=round(float(contact), 5),
                           overhang_gt45_mm2=round(float(mesh.area_faces[steep].sum()), 5))
    return dict(parts=parts, com_outside_at_z_010=outside, unknown_at_z_010=unknown,
                area_steep_mm2=round(sum(p["overhang_gt45_mm2"] for p in parts.values()), 3),
                flat_lt_1=tiny, largest_z_mm=round(float(max(m.extents[2] for m in meshes.values())), 3))


def _feet(meshes, world):
    """Identify low connected vertex patches at rest, then track them through poses.

    Reuse explicit shin IDs if available. Otherwise allow a common lower-body
    STL with uncut knees. Refuse to infer two feet from one flat or many islands.
    """
    shin = ("shin_neg_x", "shin_pos_x")
    low = min(v[:, 2].min() for v in world.values())
    top = max(v[:, 2].max() for v in world.values())
    height = (top-low)*.08
    if all(k in world for k in shin):
        return [(k, v[v[:, 2] <= v[:, 2].min()+height]) for k in shin for v in [world[k]]], "shin_ids"
    patches = []
    for name, vertices in world.items():
        ids = np.flatnonzero(vertices[:, 2] <= low+height)
        if len(ids) < 3:
            continue
        remap = np.full(len(vertices), -1)
        remap[ids] = np.arange(len(ids))
        edges = remap[meshes[name].edges]
        edges = edges[np.all(edges >= 0, axis=1)]
        graph = coo_matrix((np.ones(len(edges)), edges.T), shape=(len(ids), len(ids)))
        count, labels = connected_components(graph, directed=False)
        for i in range(count):
            group = vertices[ids[labels == i]]
            if len(group) >= 3:
                patches.append((name, group))
    if len(patches) != 2:
        return [], "ambiguous"
    return sorted(patches, key=lambda x: x[1][:, 0].mean()), "lower_8pct_components"


def standing_screen(meshes, parts, pose, stance="biped"):
    require(stance in STANCES, f"unknown stance {stance}")
    require(meshes.keys() <= pose.keys(), "pose transforms missing print parts")
    undo = {n: np.linalg.inv(p["model_to_stl"]) for n, p in parts.items()}
    world = {n: tm.transform_points(m.vertices, undo[n]) for n, m in meshes.items()}
    centers = {n: tm.transform_points([m.center_mass], undo[n])[0] for n, m in meshes.items()}
    weights = [float(m.volume) for m in meshes.values()]
    feet, method = _feet(meshes, world)

    def screen(transforms):
        com = np.average([tm.transform_points([c], transforms[n])[0] for n, c in centers.items()],
                         weights=weights, axis=0)
        floor = min(float(tm.transform_points(v, transforms[n])[:, 2].min()) for n, v in world.items())
        result = dict(status="unknown" if stance == "biped" else "not_applicable",
                      com_mm=com.round(5).tolist(), lowest_z_mm=round(floor, 5), foot_delta_mm=None,
                      contact_feet=None, margin_mm=None, sensitivity=[])
        if len(feet) != 2:
            return result
        points = [tm.transform_points(v, transforms[n]) for n, v in feet]
        minima = [float(p[:, 2].min()) for p in points]
        result.update(foot_minima_z_mm=[round(v, 5) for v in minima],
                      foot_delta_mm=round(abs(minima[0]-minima[1]), 5))
        for band in BANDS:
            patches = [p[p[:, 2] <= floor+band+1e-6, :2] for p in points]
            count = sum(len(p)>0 for p in patches)
            margin = support_margin(np.vstack(patches), com[:2])
            result["sensitivity"].append(dict(band_mm=band, contact_feet=count, margin_mm=margin))
        first = result["sensitivity"][0]
        result.update(contact_feet=first["contact_feet"], margin_mm=first["margin_mm"])
        if stance == "biped":
            if first["contact_feet"] != 2:
                result["status"] = "insufficient_contact"
            elif first["margin_mm"] is not None:
                margins = [s["margin_mm"] for s in result["sensitivity"] if s["margin_mm"] is not None]
                if min(margins) <= 0 < max(margins):
                    result["status"] = "sensitive"
                elif first["margin_mm"] > 0:
                    result["status"] = "within"
                else:
                    result["status"] = "outside"
        return result

    return dict(stance=stance, foot_method=method, foot_parts=[k for k, _ in feet],
                rest=screen({k: np.eye(4) for k in meshes}), pose=screen(pose),
                physically_verified=False, nominal_band_mm=BANDS[0])


def _guide(report):
    summary = report["standing"]
    trace = report["local_fit"]
    lines = ["# 实物验证准备", "", "## 站立几何筛查", "",
             f'预期工况为{STANCES[summary["stance"]]}。足部识别方式为 {summary["foot_method"]}。',
             "按等密度实心几何估算重心，包含打印销，不计五金与填充差异。原姿锁定足部下端 8% 高度范围的顶点，随装配变换跟踪。"
             "固定当前姿态，仅沿竖直方向落地。以全模型最低点以上 0.05 mm 为名义接触带。",
             "裕量为整体重心投影到近地足部顶点凸包最近边的有符号距离。正值在内，负值在外，接触点不足时留空。"
             "较宽接触带仅用于判断结果敏感性。未模拟刚体翻滚、地面反力、关节松弛或手持与支架受力，需按实际工况验证。",
             "", "| 姿态 | 结果 | 脚底高度差 mm | 近地足数 | 投影裕量 mm |", "|---|---|---|---|---|"]

    def fmt(value):
        return "—" if value is None else f"{value:.3f}" if isinstance(value, float) else str(value)

    for label, state in (("原姿", summary["rest"]), ("组合", summary["pose"])):
        lines.append(f'| {label} | {STATUS[state["status"]]} | {fmt(state["foot_delta_mm"])} | '
                     f'{fmt(state["contact_feet"])} | {fmt(state["margin_mm"])} |')
    if summary["rest"]["sensitivity"]:
        lines += ["", "| 接触带 mm | 原姿裕量 mm | 组合裕量 mm |", "|---|---|---|"]
        for a, b in zip(summary["rest"]["sensitivity"], summary["pose"]["sensitivity"]):
            lines.append(f'| {a["band_mm"]:.2f} | {fmt(a["margin_mm"])} | {fmt(b["margin_mm"])} |')
    if summary["stance"] == "biped" and any(summary[k]["status"] != "within" for k in ("rest", "pose")):
        lines += ["", "至少一个姿态不能据此认定可双脚站立。核对脚底、缩小目标角度或改用支架，再检查实物。"]
    lines += ["", "## 打印方向的近底截面", "",
              "这里检测每件打印时的支撑范围。以距床 0.10 mm 的截面为例，正裕量表示实心重心投影在截面凸包内。"
              "陡悬垂取面心高度超过 0.8 mm、法线向下超过 45° 的面片。实际首层、支撑和黏附仍需切片复核。",
              "", "| 零件 | 平面 mm² | 0.10 mm 截面 mm² | 岛数 | 裕量 mm | 陡悬垂 mm² |",
              "|---|---|---|---|---|---|"]
    for name, row in report["printability"]["parts"].items():
        mid = row["sections"][1]
        lines.append(f'| {name} | {fmt(row["flat_mm2"])} | {fmt(mid["area_mm2"])} | {mid["islands"]} '
                     f'| {fmt(mid["margin_mm"])} | {fmt(row["overhang_gt45_mm2"])} |')
    lines += ["", "## 局部试配", ""]
    if trace["pairs"] or trace["skipped"]:
        layout = "与通用试片同盘" if trace.get("combined") else f'分 {trace["plate_count"]} 盘'
        lines.append(f'已回读 {trace["part_count"]} 个同向局部试件，{layout}。'
                     f'跳过 {len(trace["skipped"])} 处。详见 [同向局部试配](local_fit/fit.md)。')
    else:
        lines.append("无活动接头，不生成活动局部试件。")
    return "\n".join(lines)+"\n"


def review_kit(out: Path, stance="biped", *, combined=False) -> dict:
    """Call before publishing a complete split_for_print working directory."""
    out = Path(out)
    assembly = json.loads((out/"assembly.json").read_text(encoding="utf-8"))
    motion = json.loads((out/"motion_report.json").read_text(encoding="utf-8"))
    require(assembly["source_sha256"] == motion["source_sha256"], "mismatched motion and assembly")
    meshes = {}
    for k, part in assembly["parts"].items():
        mesh = tm.load_mesh(out/f"{k}.stl")
        require(mesh.body_count == 1 and mesh.is_volume and
                len(mesh.faces) == part["triangles"] and
                np.isclose(mesh.volume, part["volume_mm3"], rtol=2e-5, atol=1e-4) and
                np.allclose(mesh.extents, part["size_mm"], atol=1e-4, rtol=0),
                f"{k}: STL differs from assembly report")
        meshes[k] = mesh
    standing = standing_screen(meshes, assembly["parts"], motion["pose"]["transforms"], stance)
    report = dict(version="4.3", source_sha256=assembly["source_sha256"], standing=standing,
                  printability=print_screen(meshes), local_fit=export_local(out, assembly, meshes, combined=combined))
    (out/"physical_review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                      allow_nan=False)+"\n", encoding="utf-8")
    (out/"physical_review.md").write_text(_guide(report), encoding="utf-8")
    return report
