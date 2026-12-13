"""Human-readable and machine-readable design review, also available before STL export."""
from __future__ import annotations

import json
from pathlib import Path

from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from matplotlib.lines import Line2D

from assembly_preview import exploded, PALETTE, GOLD, INK, PAPER

NAMES = {"waist": "腰部", "neck": "颈部", "wrist_neg_x": "手腕 −X", "wrist_pos_x": "手腕 +X",
         "knee_neg_x": "膝部 −X", "knee_pos_x": "膝部 +X"}
JOINTS = {"d_peg": "D 形防转榫", "dowel": "双定位销", "magnet": "磁吸孔"}
WHY = {"no distinct local valley": "未找到可靠的收窄处", "weak constriction": "收窄特征过弱",
       "extremity outside hand scale": "切下的体积或长度与手掌不符",
       "extremity outside head scale": "切下的体积或长度与头部不符",
       "extremity outside lower-leg scale": "切下的体积或长度与小腿不符",
       "insufficient stock for fixed joint": "没有足够材料放置接头并保留壁厚",
       "joint 1: not enough material for hole, peg root or surrounding wall": "接头周围壁厚不足",
       "plane cuts additional contours": "会误切邻近部位",
       "remainder: multiple shells, adjust the cut or repair input": "会切断其他部位"}


def design_sheet(assembly, report, out):
    """Both views share part colours, with a compact key to the actual cuts."""
    names = [n for n in assembly.parts if n not in assembly.pin_axes]
    colors = {n: PALETTE[i % len(PALETTE)] for i, n in enumerate(names)}
    colors.update({n: GOLD for n in assembly.pin_axes})
    fig = Figure(figsize=(15, 9.5), facecolor=PAPER)
    fonts = ["/System/Library/Fonts/STHeiti Medium.ttc", "C:/Windows/Fonts/msyh.ttc",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]
    font = next((FontProperties(fname=f) for f in fonts if Path(f).exists()), None)
    accent, secondary = "#106E70", "#48637A"

    def label(x, y, value, size, color=INK, *, bold=False, cjk=False, align="left"):
        fig.text(x, y, value, fontsize=size, va="center", ha=align, color=color,
                 weight="bold" if bold else "normal", fontproperties=font if cjk else None)

    def rule(x0, x1, y, color="#C9D6DE", width=.8):
        fig.add_artist(Line2D([x0, x1], [y, y], lw=width, color=color, solid_capstyle="butt"))

    label(.037, .943, "CODE TO PRINT     /     ASSEMBLY   2.0", 12, accent, bold=True)
    label(.963, .943, f'{len(assembly.cuts):02}  CUTS      /      {len(colors):02}  PARTS      /      MM',
          11, secondary, align="right", bold=True)
    rule(.037, .963, .9, INK, 1.3)
    for x, title, fallback, assembled, view in [
            (.035, "合模预览", "Assembled", True, (.26, -1., .12)),
            (.342, "分件预览", "Exploded", False, (.56, -.85, .26))]:
        label(x, .855, title if font else fallback, 17, cjk=True, bold=True)
        ax = fig.add_axes([x-.02, .095, .337, .725])
        ax.imshow(exploded(assembly, colors, assembled=assembled, view=view))
        ax.axis("off")
    label(.672, .855, "切面与接头" if font else "Cut plan", 17, cjk=True, bold=True)
    for i, (item, cut) in enumerate(zip(report["decisions"], assembly.cuts)):
        y = .782-i*.117
        rule(.672, .963, y+.031)
        rule(.672, .691, y-.018, colors[item["child"]], 18)
        name = item["landmark"]
        label(.708, y, NAMES[name] if font else name, 14, cjk=True, bold=True)
        label(.963, y, f'Z  {item["center_mm"][2]:.1f} mm', 11, secondary, align="right")
        j = cut["joints"][0]
        kind = JOINTS[j["type"]] if font else j["type"]
        label(.708, y-.045, f'{kind}   Ø {j["diameter_mm"]:g}  ×  {j.get("pin_length_mm", j["depth_mm"]):g} mm',
              11.5, secondary, cjk=True)
    rule(.037, .963, .088)
    label(.037, .046, "AUTO PLAN     /     Z-UP", 10, accent, bold=True)
    note = "颜色区分零件，金色表示独立销。切片前请核对接缝、支撑与孔位。" if font else (
        "Colours identify parts. Gold indicates pins. Check seams, supports and sockets before slicing.")
    label(.963, .046, note, 11, secondary, cjk=True, align="right")
    fig.savefig(out / "auto_preview.png", dpi=150)
    fig.clear()


def review(assembly, report, out):
    lines = ["# 自动分件复核 · V2.0", "", "对照 auto_preview.png 查看接缝，正负 X 按模型坐标区分。"
             "下表为切割顺序，装配时反向进行。", "",
             "| 部位 | 分出零件 | 切面中心高度 mm | 截面积 mm² | 接缝周长 mm | 接头 |",
             "|---|---|---:|---:|---:|---|"]
    for decision, cut in zip(report["decisions"], assembly.cuts):
        j = cut["joints"][0]
        lines.append(f'| {NAMES[decision["landmark"]]} | `{cut["child"]}` | {decision["center_mm"][2]:.2f} '
                     f'| {decision["area_mm2"]:.2f} | {decision["perimeter_mm"]:.2f} '
                     f'| {JOINTS[j["type"]]} Ø{j["diameter_mm"]:g} |')
    if report["skipped"]:
        lines += ["", "## 保留在原件上的部位", ""]
        for item in report["skipped"]:
            why = "、".join(WHY.get(r, r) for r in item["reasons"])
            lines.append(f'- {NAMES[item["landmark"]]}　{why}。')
    lines += ["", "## 打印朝向", "", "旋转顺序为世界 X、Y、Z。导出的 STL 已应用旋转，无需再转。",
              "悬垂统计仅覆盖面心离床超过 0.8 mm 的三角面。重心按均匀实心估算，仍需切片确认支撑。", "",
              "| 零件 | 旋转角 ° | 贴床 mm² | 悬垂 >45° | 重心投影 |", "|---|---|---:|---:|---|"]
    for name, record in report["orientations"].items():
        best = record["selected"]
        rotation = " / ".join(f"{round(x, 1) or 0:.1f}" for x in best["rotation_deg"])
        status = "在接触面凸包内" if best["center_supported"] else "**需复核支撑和裙边**"
        lines.append(f'| `{name}` | {rotation} | {best["bed_contact_mm2"]:.2f} '
                     f'| {best["overhang_gt45_pct"]:.2f}% | {status} |')
    if "reassembly" in report:
        r = report["reassembly"]
        lines += ["", "## 导出后回装", "",
                  f'回读全部 STL 并逆变换，逐对检查 {r["pairs"]} 组。最大重叠体积 '
                  f'{r["max_overlap_mm3"]:.7f} mm³，判退值 {r["tolerance_mm3"]:g} mm³。'
                  f'包围盒坐标最大误差 {r["max_bounds_error_mm"]:.7f} mm。']
    lines += ["", "这是一份几何建议。检查装甲、面部及手指附近的接缝，再按原比例试印接头。"
              "如需调整，请编辑 plan.json 并对原始整模重新执行 --plan。", ""]
    (out / "auto_review.md").write_text("\n".join(lines), encoding="utf-8")
    (out / "auto_report.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    design_sheet(assembly, report, out)
