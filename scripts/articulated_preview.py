"""Static assembly and true section drawings with the sampled single-axis motion ranges."""
from __future__ import annotations

import math
from pathlib import Path

from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from matplotlib.lines import Line2D
from matplotlib.patches import PathPatch
from matplotlib.path import Path as DrawPath
import numpy as np

from assembly_geometry import frame, unit
from assembly_preview import GOLD, INK, PAPER, exploded
from articulated_hinge import hardware_solids


FIXED = ("#7d94ab", "#4c7396", "#9eb0bf", "#527f94")
MOVING = ("#22a491", "#e37345", "#8d79d6", "#bd6193", "#65934a", "#338ecd")
SLATE, ACCENT, HAIRLINE = "#48657a", "#087a74", "#c6d6df"
FONTS = ("/System/Library/Fonts/STHeiti Medium.ttc", "C:/Windows/Fonts/msyh.ttc",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc")


def _section(ax, assembly, cut, joint, colors):
    """Slice both printed solids in the same joint-centred longitudinal plane."""
    axes = frame(cut)
    x, y, z = axes.T
    pieces = [(assembly.parts[name], colors[name]) for name in (cut["parent"], cut["child"])]
    if joint["type"] == "ball":
        # Avoid cutting down the centre of either cardinal socket slot.
        x = unit(x + y)
    elif "screw_length_mm" in joint:
        pose = np.column_stack([axes, joint["center_mm"]])
        pieces.extend((solid, GOLD) for solid in hardware_solids(pose, joint).values())
    basis = np.stack([x, z, np.cross(x, z)])
    transform = np.column_stack([basis, -basis @ joint["center_mm"]])
    for solid, color in pieces:
        loops = solid.transform(transform).slice(0).to_polygons()
        if loops:
            paths = [DrawPath(np.vstack([p, p[0]]), closed=True) for p in loops]
            ax.add_patch(PathPatch(DrawPath.make_compound_path(*paths), facecolor=color,
                                   edgecolor=INK, linewidth=.65))
    reach = max(5., .86*joint["diameter_mm"], .82*joint["depth_mm"])
    ax.set(xlim=(-1.23*reach, 1.23*reach), ylim=(-reach, reach), aspect="equal", facecolor="white")
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_color(HAIRLINE)
    for line in [ax.axvline, ax.axhline]:
        line(0, color=INK, linewidth=.6, linestyle=(0, (6, 3, 1, 3)), alpha=.65)
    ax.plot(0, 0, "o", markersize=3.5, color="white", markeredgecolor=INK)


def _degree(value):
    return f'{value or 0:g}°'.replace("-", "−")


def _page(assembly, report, colors, views, font, page, total):
    fig = Figure(figsize=(16, 10), facecolor=PAPER)
    rows = report["motion"][page*3:page*3+3]

    def label(x, y, text, size, color=INK, *, bold=False, right=False, zh=None):
        fig.text(x, y, zh if zh and font else text, fontsize=size, color=color,
                 ha="right" if right else "left", va="center", weight="bold" if bold else "normal",
                 fontproperties=font if zh and font else None)

    def line(x0, x1, y, color=HAIRLINE, width=.75):
        fig.add_artist(Line2D([x0, x1], [y, y], color=color, lw=width, solid_capstyle="butt"))

    label(.034, .949, "CODE TO PRINT    /    MOTION   3.0", 13, ACCENT, bold=True)
    label(.966, .949, f'{len(assembly.parts):02}   PARTS      /      {len(report["motion"]):02}   JOINTS'
          f'         •         {page+1:02}   OF   {total:02}', 11, SLATE, bold=True, right=True)
    line(.034, .966, .907, INK, 1.25)
    for left, name, zh, image in [(.034, "Assembled", "合模预览", views[0]),
                                  (.312, "Exploded", "分件预览", views[1])]:
        label(left, .857, name, 17, bold=True, zh=zh)
        ax = fig.add_axes([left-.008, .108, .274, .689])
        ax.imshow(image)
        ax.axis("off")
    label(.591, .857, "Joint sections", 17, bold=True, zh="关节剖面")
    label(.754, .857, "Sampled ranges", 17, bold=True, zh="单轴活动范围")
    if "step_deg" in report:
        step = _degree(report["step_deg"])
        label(.966, .857, f"Step {step}", 10, SLATE, right=True, zh=f"步长 {step}")
    cuts = {c["child"]: c for c in assembly.cuts}
    extent = max(abs(a[k]) for motion in report["motion"] for a in motion["axes"]
                 for k in ("min_deg", "max_deg"))
    limit = max(15, math.ceil(extent/15)*15)
    for i, item in enumerate(rows):
        child, kind = item["child"], item["type"]
        cut = cuts[child]
        joint = next(j for j in cut["joints"] if j["type"] == kind)
        color = colors[child]
        y = .813-(i+.5)*.71/len(rows)
        line(.591, .966, .813-i*.71/len(rows))
        _section(fig.add_axes([.591, y-.095, .145, .19]), assembly, cut, joint, colors)
        line(.754, .766, y+.078, color, 13)
        english, zh = ("Ball joint", "球关节") if kind == "ball" else ("Hinge", "铰链")
        label(.775, y+.078, english, 15, bold=True, zh=zh)
        label(.966, y+.078, child if len(child) <= 17 else child[:9]+"…"+child[-6:], 10, SLATE, right=True)
        english, zh = ("Ball", "球头") if kind == "ball" else ("Bore", "轴孔")
        diameter = f'  Ø {joint["diameter_mm"]:g} mm'
        label(.754, y+.033, english+diameter, 10, SLATE, zh=zh+diameter)
        if "screw_length_mm" in joint:
            label(.966, y+.033, f'M{joint["screw_diameter_mm"]:g} × {joint["screw_length_mm"]:g} mm',
                  10, SLATE, right=True)
        elif "radial_clearance_mm" in joint:
            gap = f'  {joint["radial_clearance_mm"]:g} mm'
            label(.966, y+.033, "Radial gap"+gap, 10, SLATE, right=True, zh="径向间隙"+gap)
        axes = item["axes"]
        for index, spec in enumerate(axes):
            cy = y-.047 + (.5*(len(axes)-1)-index)*.04
            lo, hi = spec["min_deg"], spec["max_deg"]
            label(.754, cy, spec["label"], 10, SLATE, bold=True)
            line(.777, .865, cy, HAIRLINE, 2)
            line(.821+.044*lo/limit, .821+.044*hi/limit, cy, color, 4.8)
            fig.add_artist(Line2D([.821, .821], [cy-.008, cy+.008], color=INK, lw=.9))
            bounds = f"{_degree(lo)}  /  {_degree(hi)}"
            label(.966, cy, bounds, min(11.5, 166/len(bounds)), right=True)
    line(.034, .966, .093, INK)
    label(.034, .047, "Local axes   /   Independent view scales   /   Gold in section = hardware", 10, ACCENT,
          zh="局部坐标轴   /   各视图单独缩放   /   剖面中的金色代表五金件")
    label(.966, .047, "Angles are discrete geometry checks. Physical fit and holding force require testing.",
          11, SLATE, right=True, zh="角度来自数字模型的离散碰撞检查，未做实物测量。松紧和姿态保持能力需试印验证。")
    return fig


def render(assembly, report, out):
    """Render three joints per sheet and reuse the views for subsequent pages."""
    font = next((FontProperties(fname=f) for f in FONTS if Path(f).is_file()), None)
    colors = {name: FIXED[i % len(FIXED)] for i, name in enumerate(assembly.parts)}
    colors.update({name: GOLD for name in assembly.pin_axes})
    colors.update({m["child"]: MOVING[i % len(MOVING)] for i, m in enumerate(report["motion"])})
    views = [exploded(assembly, colors, assembled=True, view=(.21, -1., .12)),
             exploded(assembly, colors, view=(.54, -.86, .26))]
    total = math.ceil(len(report["motion"])/3)
    for page in range(total):
        fig = _page(assembly, report, colors, views, font, page, total)
        suffix = f"_{page+1:02}" if page else ""
        fig.savefig(out / f"motion_preview{suffix}.png", dpi=180)
        fig.clear()
    if "pose" in report:
        pose_sheet(assembly, report, colors, font, out)


def pose_sheet(assembly, report, colors, font, out):
    """Show the checked end pose and neutral reference, including purchased parts."""
    from assembly_geometry import Assembly
    from articulated_motion import scene_parts

    pose = report["pose"]
    shapes, _ = scene_parts(assembly)
    colors = {name: colors.get(name, GOLD) for name in shapes}
    moved = {n: s.transform(np.array(pose["transforms"][n])[:3]) for n, s in shapes.items()}
    fig = Figure(figsize=(16, 10), facecolor=PAPER)
    fig.text(.034, .943, "CODE TO PRINT    /    POSE   3.0", color=ACCENT, fontsize=13, weight="bold")
    fig.text(.966, .943, f'{pose["samples"]:02}   PATH SAMPLES      /      LOCAL AXES',
             color=SLATE, ha="right", fontsize=11, weight="bold")
    for y in [.909, .125]:
        fig.add_artist(Line2D([.034, .966], [y, y], color=SLATE, lw=1))
    front = (.21, -1., .12)
    for i, (en, zh, parts, view) in enumerate([
        ("Neutral", "原始姿势", shapes, front),
        ("Combined pose", "组合姿势", moved, front),
        ("Side view", "侧面观察", moved, (.93, -.34, .12)),
    ]):
        x = .188 + .312*i
        fig.text(x, .846, zh if font else en, color=INK, fontsize=16, ha="center", fontproperties=font)
        ax = fig.add_axes([x-.147, .143, .294, .66])
        ax.imshow(exploded(Assembly(parts), colors, assembled=True, view=view))
        ax.axis("off")
    angles = [name+"   "+"  ".join(k+" "+_degree(v) for k, v in sorted(group.items()))
              for name, group in pose["angles_deg"].items()]
    detail = "      /      ".join(angles) or "0°"
    if len(detail) > 135:
        detail = "See motion.md for the full set of angles."
    fig.text(.5, .077, detail, color=ACCENT, weight="bold", fontsize=12, ha="center")
    fig.text(.5, .033, "各视图单独缩放。已检查同步转动路径的采样点，未验证平衡、实物松紧或承重。"
             if font else "Views scaled independently. Sampled path only. Balance, fit and load unverified.",
             fontproperties=font, ha="center", fontsize=11, color=SLATE)
    fig.savefig(out / "pose_preview.png", dpi=160)
    fig.clear()
