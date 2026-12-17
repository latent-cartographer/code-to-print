"""Compare V4 connector candidates without re-scoring or changing the selected kit."""
from __future__ import annotations

import math

from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle

from articulated_preview import ACCENT, HAIRLINE, JOINTS, SITES, SLATE, part_colors, sheet_font
from assembly_preview import INK, PAPER, exploded
from assembly_review import NAMES, WHY


PROFILES = {"balanced": "均衡", "mobility": "活动优先", "printability": "打印优先", "display": "展示优先"}
METRICS = {"motion": "活动", "load": "承重", "printability": "打印", "seam": "接缝",
           "assembly": "装配", "fit": "配合"}


def _ranked(decision):
    """Keep the actual choice first. A high pre-score can still fail later checks."""
    return sorted(decision["candidates"], key=lambda c: (
        c["id"] != decision["selected"], c["status"] != "ok", -(c.get("score") or 0)))


def _number(value):
    return "—" if value is None else f"{value:g}"


def _text(value):
    return " ".join(str(value).splitlines()).replace("|", r"\|")


def _ranges(axes):
    return "、".join(f"{axis} {lo:g}° 至 {hi:g}°" for axis, (lo, hi) in axes.items())


def _reason(reason):
    # Keep the original diagnostic alongside common failure categories.
    translations = {
        "required type:": "不符合指定接头类型",
        "hardware disabled": "已禁用外购五金",
        "no useful travel on requested axes": "指定方向无有效行程",
        "measured holding torque below": "实测保持力矩低于要求",
        "slot or wall too fine": "槽或壁对当前喷嘴过细",
        "incompatible downstream:": "与后续切分或整模检查冲突",
        "insufficient socket wall": "孔壁或接头根部材料不足",
        "blocked during insertion": "插入路径受阻",
        "section exceeds local relief": "切面超出局部避让范围",
    }
    hint = next((zh for en, zh in translations.items() if en in reason), None)
    return (hint+"　" if hint else "") + _text(reason)


def _guide(selection):
    headings = " | ".join(METRICS.values())
    weights = " | ".join(f'{selection["weights"][k]*100:g}%' for k in METRICS)
    lines = [
        "# 接头选型 · V4.5", "",
        f'**{PROFILES[selection["profile"]]}**　{selection["material"]}　'
        f'喷嘴 Ø{selection["nozzle_mm"]:g} mm　密度 {selection["density_g_cm3"]:g} g/cm³　'
        f'步长 {selection["step_deg"]:g}°', "",
        "按部位依次比较，每项和总分均为百分制。角度是选择该部位时的单轴预筛结果，"
        "后续切分可能改变活动范围。最终整模检查见 [motion.md](motion.md)。", "",
        "高分方案仍可能与后续切分或组合检查冲突。未通过的方案若已有得分，保留初评分供排查。"
        "直径栏中，铰链标注轴孔直径，转轴标注轴头直径。", "",
        "承重评分是比较指标。预筛表只列旧格式参考力矩，绑定样件的实测值与最终核验见 holding_gate.json。请先试印。", "",
        f"| 权重 | {headings} |", "|---|" + "---:|"*len(METRICS), f"| 占比 | {weights} |", "",
    ]
    for decision in selection["decisions"]:
        child, chosen = decision["child"], decision["selected"]
        site = SITES[child][1]+" · " if child in SITES else ""
        lines += [f"## {site}`{child}`", ""]
        if decision.get("target_deg"):
            lines += ["目标范围　"+_ranges(decision["target_deg"]), ""]
        lines += [f"| 候选 | 接头 | 直径 mm | 判定 | 总分 | {headings} |",
                  "|---|---|---:|---|"+"---:|"*(1+len(METRICS))]
        notes = []
        for c in _ranked(decision):
            ident = c["id"]
            name = JOINTS[c["type"]][1]
            ok = c["status"] == "ok"
            status = "**采用**" if ident == chosen else ("备选" if ok else "未通过")
            scores = [c.get("score"), *(c.get("metrics", {}).get(k) for k in METRICS)]
            cells = [f"`{ident}`", name, _number(c.get("diameter_mm")), status, *map(_number, scores)]
            lines.append("| " + " | ".join(cells) + " |")
            limits = _ranges(c.get("ranges_deg", {}))
            detail = limits or ("固定连接" if ok else "")
            if limits:
                measured = _number(c["measured_nmm"]) + " N·mm" if c["measured_nmm"] is not None else "未提供"
                detail += f'　重力矩 {_number(c["gravity_nmm"])} N·mm　实测保持力矩 {measured}'
            if c.get("offset_from_baseline_mm", 0) > .01:
                detail += f'　切点偏移 {c["offset_from_baseline_mm"]:g} mm'
            if not ok:
                detail = "未通过　"+_reason(c["reason"])+("　"+detail if detail else "")
            notes.append(f"- `{ident}`　{detail}")
        lines += ["", *notes, ""]
    if selection["skipped"]:
        lines += ["## 跳过的部位", ""]
        for item in selection["skipped"]:
            landmark = item["landmark"]
            why = "、".join(_text(WHY.get(s, s)) for s in item["reasons"])
            lines.append(f'- {NAMES.get(landmark, landmark)}　{why}')
        lines.append("")
    return "\n".join(lines)


def _sheet(selection, colors, image, font, page, total):
    fig = Figure(figsize=(18, 10.5), facecolor=PAPER)
    decisions = selection["decisions"][page*8:page*8+8]
    lang = int(font is not None)

    def label(x, y, text, size=12, color=INK, *, zh=None, bold=False, right=False):
        fig.text(x, y, zh if font and zh else text, fontsize=size, color=color,
                 weight="bold" if bold else "normal", va="center", ha="right" if right else "left",
                 fontproperties=font if zh else None)

    def line(x0, x1, y, color=HAIRLINE, width=.75):
        fig.add_artist(Line2D([x0, x1], [y, y], lw=width, color=color, solid_capstyle="butt"))

    def bar(x, y, score, selected, width):
        color = ACCENT if selected else "#6685a2"
        line(x, x+.06, y, HAIRLINE, width)
        line(x, x+.06*score/100, y, color, width)
        label(x+.093, y, f"{score:.1f}", 11, color, bold=selected, right=True)

    label(.033, .945, "CODE TO PRINT    /    SELECTION   4.5", 14, ACCENT, bold=True)
    label(.967, .945, f'{selection["profile"].upper()}     /     {selection["material"]}     /     '
          f'Ø {selection["nozzle_mm"]:g} mm        •        {page+1:02}  OF  {total:02}', 12, SLATE, right=True)
    line(.033, .967, .9, INK, 1.2)
    label(.033, .847, "Selected assembly", 17, bold=True, zh="选型合模")
    ax = fig.add_axes([.017, .134, .278, .662])
    ax.imshow(image)
    ax.axis("off")
    label(.306, .847, "Site", 15, bold=True, zh="部位")
    columns = (.435, .555, .671, .787)
    for i, x in enumerate(columns):
        label(x, .847, f"Option {i}" if i else "Selected", 15, SLATE if i else ACCENT,
              bold=True, zh=f"备选 {i}" if i else "采用")
    label(.966, .847, "Passed", 14, SLATE, right=True, zh="通过 / 总数")
    height = .455 if len(decisions) <= 4 else .637
    dy = min(.17, height/max(1, len(decisions)))
    top = .805
    bottom = top - dy*len(decisions)
    if decisions:
        fig.add_artist(Rectangle((.423, bottom), .117, top-bottom, color="#d9eeeb", lw=0))
    else:
        label(.306, .55, "No candidates selected.", 16, SLATE, zh="没有选中的接头。")
    for i, decision in enumerate(decisions):
        y = top - dy*(i+.5)
        line(.306, .967, y+dy*.5)
        child = decision["child"]
        candidates = _ranked(decision)
        passed = sum(c["status"] == "ok" for c in candidates)
        line(.306, .317, y, colors[child], 14)
        if child in SITES:
            label(.326, y+.012, SITES[child][0], 13, zh=SITES[child][1], bold=True)
            label(.326, y-.015, child, 9.4, SLATE)
        else:
            label(.326, y, child if len(child) <= 16 else child[:9]+"…"+child[-5:], 11)
        label(.966, y, f"{passed}  /  {len(candidates)}", 13, SLATE, right=True)
        for n, x in enumerate(columns):
            if n >= len(candidates):
                label(x, y, "—", 13, HAIRLINE)
                continue
            c = candidates[n]
            name = JOINTS[c["type"]][lang]
            size = "  Ø "+_number(c["diameter_mm"]) if c.get("diameter_mm") else ""
            if not size and c["id"].startswith(("ball-", "swivel-")):
                size = "  Ø "+c["id"].split("-", 1)[1]
            label(x, y+.014, name+size, 12, INK if not n else SLATE, zh=name+size, bold=not n)
            if c["status"] != "ok":
                label(x, y-.016, "Rejected", 10, "#994528", zh="未通过")
                continue
            bar(x, y-.016, c["score"], n == 0, 4)
    line(.306, .967, bottom)
    if len(decisions) == 1:
        # A single cut leaves room to compare component scores in the same columns.
        label(.306, .606, "Metric", 12, SLATE, bold=True, zh="分项")
        label(.966, .606, "Weight", 12, SLATE, right=True, zh="权重")
        for index, (metric, zh) in enumerate(METRICS.items()):
            y = .552-index*.066
            label(.306, y, metric.capitalize(), 12, SLATE, zh=zh)
            label(.966, y, f'{selection["weights"][metric]:.1%}', 11, SLATE, right=True)
            for n, (x, candidate) in enumerate(zip(columns, candidates)):
                if candidate["status"] != "ok":
                    label(x, y, "—", 12, HAIRLINE)
                    continue
                bar(x, y, candidate["metrics"][metric], n == 0, 3)
    elif 2 <= len(decisions) <= 4:
        y = (bottom+.162)/2
        label(.306, y, "Weights", 13, SLATE, bold=True, zh="分项权重")
        for index, (metric, zh) in enumerate(METRICS.items()):
            x = .435+.092*index
            label(x, y+.02, metric.capitalize(), 11, SLATE, zh=zh)
            label(x, y-.021, f'{selection["weights"][metric]:.1%}', 13, ACCENT, bold=True)
    label(.306, .125, "Up to three alternatives per site. Scores out of 100. See selection.md for all results.",
          11, SLATE, zh="每处最多展示三个备选。得分满分为 100，全部候选、分项和未通过原因见 selection.md。")
    line(.033, .967, .09, INK)
    label(.033, .044, "ASSEMBLY   /   MM", 11, ACCENT, bold=True)
    label(.967, .044, "Preliminary scores only. Physical load unverified. Final motion checks in motion.md.",
          11, SLATE, right=True, zh="评分来自各部位单轴预筛，承重为估算，未经实物验证。整模活动范围见 motion.md。")
    return fig


def render_selection(assembly, report, out):
    """Write all candidate details and a landscape comparison of the selected components."""
    selection = report["selection"]
    (out / "selection.md").write_text(_guide(selection), encoding="utf-8")
    colors = part_colors(assembly, report)
    image = exploded(assembly, colors, assembled=True, view=(.21, -1., .12))
    font = sheet_font()
    total = max(1, math.ceil(len(selection["decisions"])/8))
    for page in range(total):
        fig = _sheet(selection, colors, image, font, page, total)
        suffix = f"_{page+1:02}" if page else ""
        fig.savefig(out / f"selection{suffix}.png", dpi=160)
        fig.clear()
