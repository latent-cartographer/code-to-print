"""Bind a V3 or V4 plan to its source, check its motion, and write inspection material."""
from __future__ import annotations

import json
from pathlib import Path

from articulated_build import automatic, build_motion
from articulated_motion import analyze, check_pose, preview_pose, save_pose
from assembly_geometry import require
from joint_acceptance import holding_gate, measurement_template


def prepare(solid, source_hash, bed, plan, regions, wall, magnetic, waist_ball, step, pose_path,
            *, adaptive=False, profile=None, preferences=None, baseline=None, validate_export=None):
    if step is None:
        step = plan.get("step_deg", 3.) if plan else 3.
    angles = plan.get("requested_pose") if plan else None
    if pose_path is not None:
        angles = json.loads(Path(pose_path).read_text(encoding="utf-8"))
        require(isinstance(angles, dict), "expected a pose object")
    if adaptive:
        from adaptive_planner import plan_adaptive
        assembly, plan, data, report = plan_adaptive(
            solid, bed, regions=regions, wall=wall, magnetic=magnetic, step=step,
            profile=profile, preferences=preferences, baseline=baseline, pose=angles, source_hash=source_hash,
            validate_export=validate_export)
        data["selection"].update(source_sha256=source_hash, build_volume_mm=bed)
    elif plan is None:
        assembly, plan, data = automatic(solid, bed, regions=regions, wall=wall,
                                          magnetic=magnetic, waist_ball=waist_ball)
    else:
        require(plan.get("source_sha256", source_hash) == source_hash, "source_sha256 mismatch")
        assembly, plan, data = build_motion(solid, plan, bed)
    plan.update(source_sha256=source_hash, step_deg=step)
    if not adaptive:
        report = analyze(assembly, step, plan.get("holding_nmm"), density=plan.get("density_g_cm3", 1.24),
                         allow_fixed=plan["version"] == 4)
        report["holding_gate"] = holding_gate(assembly, plan, report)
    if "pose" in report:
        pose = report["pose"]
    elif angles is None:
        pose = preview_pose(assembly, report)
    else:
        pose = check_pose(assembly, report, angles)
        if plan["version"] == 4:
            plan["requested_pose"] = angles
    report.update(version=plan["version"], density_g_cm3=plan.get("density_g_cm3", 1.24),
                  source_sha256=source_hash, build_volume_mm=bed, pose=pose, cuts=assembly.cuts,
                  print_rotations_deg=plan["print_rotations_deg"], **data)
    return assembly, plan, report


def guide(report):
    neutral, pose = report["neutral"], report["pose"]
    lines = ["# 活动关节检查", "",
             f'原位检查 {neutral["objects"]} 个物体、{neutral["pairs"]} 对，包含所用铰链的五金和垫片。'
             f'单轴步长 {report["step_deg"]:g}°，合计 {report["samples"]} 次采样（含原位与首次碰撞）。',
             "下表为其余关节静止时，从原位连续通过的采样点。到达扫描边界仍未碰撞的方向以 * 标明。"
             "角度按切面局部坐标系定义，采样间可能有遗漏。", "",
             "| 转动零件 | 局部轴 | 通过范围 | 首次相交的角度和零件 |", "|---|---|---|---|"]
    if "selection" in report:
        lines[2:2] = ["选型的逐项比较和淘汰原因见 selection.md。此处报告最终整模复核值。", ""]
    if not report["motion"]:
        lines[2:2] = ["本方案全部采用固定连接，无活动范围或持姿力矩数据。", ""]
    for m in report["motion"]:
        for axis in m["axes"]:
            bounds = []
            for value, limit in zip((axis["min_deg"], axis["max_deg"]), axis["test_horizon_deg"]):
                bounds.append(f"{value:g}°" + ("\\*" if value == limit else ""))
            hits = "、".join(f'{h["deg"]:g}° {h["moving"]} / {h["fixed"]}' for h in axis["first_blocked"])
            lines.append(f'| {m["child"]} | {axis["label"]} | {" 至 ".join(bounds)} | {hits or "未遇碰撞"} |')
    lines += ["", "## 组合姿势", "",
              f'沿各轴同步插值检查了 {pose["samples"]} 个姿态（含原位）。pose.glb 供静态查看，'
              '碰撞通过并不保证能站立。打印请用分盘 3MF 或单件 STL。', "", "转角单位为度，可另存为 JSON 供 --pose 使用。",
              "", "```json", json.dumps(pose["angles_deg"], indent=2), "```", "",
              "## 姿态保持", "",
              f'以密度 {report["density_g_cm3"]:g} g/cm³ 的实心打印件估算。'
              "保持下游零件原始相对姿态，取重力方向最不利时的力矩。"
              "未计入五金、配重、填充差异或其他关节摆动，实际松紧、磨损和强度须试印。", "",
              "| 关节 | 下游实心质量 g | 原姿 N·mm | 最不利方向 N·mm | 输入实测值 N·mm | 实测 / 最不利 |",
              "|---|---|---|---|---|---|"]
    for m in report["motion"]:
        h = m["holding"]
        values = [h["solid_mass_g"], h["neutral_gravity_nmm"], h["gravity_bound_nmm"], h["measured_nmm"], h["ratio"]]
        lines.append(f'| {m["child"]} | ' + " | ".join("未测" if v is None else f"{v:g}" for v in values) + " |")
    gate = report["holding_gate"]
    status = {"pass": "实测力矩符合设定余量", "pending": "待验证", "fail": "实测力矩不足",
              "not_applicable": "全固定，不适用"}
    reasons = {"unmeasured": "未测", "below_minimum": "低于门槛或为零",
               "stale_fingerprint": "模型、方向或工艺变化，旧测值失效",
               "missing_process_metadata": "工艺信息不足", "matched_measurement": "样品记录匹配",
               "unbound_legacy_value": "旧格式测值仅作参考"}
    lines += ["", f'**保持力矩复核 · {status[gate["status"]]}**。要求为最终重力矩的 {gate["min_hold_ratio"]:g} 倍，且读数须大于零。'
              '此项只评估实测起滑力矩，不替代整体实物验收。', ""]
    for child, item in gate["joints"].items():
        lines.append(f'- {child} · {item["candidate"]}，要求 {item["required_nmm"]:.5g} N·mm，{reasons[item["reason"]]}。')
    if gate["joints"]:
        if gate["missing_metadata"]:
            lines.append("- 缺少工艺字段 " + "、".join(gate["missing_metadata"]) + "。补全后重新生成模板。")
        lines += ["", "在正式层向试件上测起滑力（N）乘垂直力臂（mm），球关节取多方向的较小值。"
                  "用 measurement_template.json 按样件填写测量值、样件 ID 和循环次数，"
                  "将 holding_evidence 合并到 V4 偏好或 V4 计划。请移除同一候选的旧 holding_nmm。"
                  "若方向、尺寸或工艺有变，需重新试印。"]
    lines += ["", "## 试配与支撑", "",
              "按原尺寸试印，清理残料后先干装。活动面禁胶。小件和五金请远离儿童。"]
    kinds = {m["type"] for m in report["motion"]}
    if kinds.intersection({"ball", "swivel"}):
        lines.append("检查球窝或转轴开槽是否贯通，压合时出现发白或开裂应停止。")
    if "hinge" in kinds:
        lines.append("铰链逐步调紧，确认能保持姿势且仍可转动。")
    lines.append("")
    for name, entry in report["orientations"].items():
        choice = entry["selected"]
        if report["print_rotations_deg"].get(name) != choice["rotation_deg"]:
            lines.append(f"- {name} 使用自定朝向，请在切片软件重新检查贴床、重心和悬垂。")
        elif not choice["center_supported"] or choice["bed_contact_mm2"] < 1:
            lines.append(f'- {name} 推荐朝向平面贴床约 {choice["bed_contact_mm2"]:g} mm²，'
                         "底面支撑不足，请调整朝向或补足支撑并检查首层。")
    for item in report.get("fallback", []):
        lines.append(f'- {item["child"]} 回退至固定连接，原因为 {item["reason"]}。')
    for item in report.get("skipped", []):
        lines.append(f'- 跳过 {item["landmark"]}，原因见 motion_report.json。')
    return "\n".join(lines) + "\n"


def write_motion(assembly, report, out):
    from articulated_preview import render
    gate = report["holding_gate"]
    for name, data in (("holding_gate", gate), ("measurement_template", measurement_template(gate))):
        (out / (name + ".json")).write_text(json.dumps(data, ensure_ascii=False, indent=2,
                                                       allow_nan=False) + "\n", encoding="utf-8")
    (out / "motion_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False,
                                                        allow_nan=False) + "\n", encoding="utf-8")
    (out / "motion.md").write_text(guide(report), encoding="utf-8")
    save_pose(assembly, report["pose"], out / "pose.glb")
    render(assembly, report, out)
    if "selection" in report:
        from adaptive_report import render_selection
        (out / "selection.json").write_text(json.dumps(report["selection"], ensure_ascii=False, indent=2,
                                                       allow_nan=False) + "\n", encoding="utf-8")
        render_selection(assembly, report, out)
        from adaptive_viewer import write_viewer
        write_viewer(report, out)
