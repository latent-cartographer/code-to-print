"""Final assembly diagnostics for the standalone Chinese release page."""
from html import escape

from physical_review import STANCES, STATUS
from standing46 import POSITIONS, margin_text, standing_issues

PARTS = {'head': '头部', 'torso': '躯干', 'upper_arm_neg_x': '上臂（−X）',
         'upper_arm_pos_x': '上臂（+X）', 'body': '主体'}


def part(n):
    return escape(PARTS.get(n, n))


def standing_html(s, base_passed, *, uncertain=False):
    if uncertain:
        return ('<h3>支撑方式待复核</h3><p>无法可靠确定肢体或接地方式，'
                '保留完整外形。请确认支撑面和实际摆放方式。</p>')
    title = f'<h3>独立站立 · {STANCES[s["stance"]]}</h3>'
    if s['stance'] in ('stand', 'handheld'):
        return title + '<p>此用途不要求独立站立。支架承载或手持稳定性需另行验证。</p>'
    rows = []
    for key, label in POSITIONS:
        r = s[key]
        contact = r['contact_feet']
        margins = [p['margin_mm'] for p in r['sensitivity'] if p['margin_mm'] is not None]
        span = '未确定' if not margins else f'{min(margins):+.3f} 至 {max(margins):+.3f}'
        rows.append(f'<tr><td>{label}</td><td>{STATUS[r["status"]]}</td>'
                    f'<td>{contact if contact is not None else "未知"}</td>'
                    f'<td>{margin_text(r["margin_mm"])}</td><td>{span}</td></tr>')
    detail = ('脚槽装入检查通过，带底座站稳与否仍待实测。' if base_passed
              else '未确认可用底座，需另行确认支撑方式。')
    if standing_issues(s):
        detail = ('建议使用配套底座。' if base_passed else '请先复核支撑。') + detail
    return (title + '<div class=grid><table><thead><tr><th>姿态</th><th>结果</th><th>接地足数</th>'
            '<th>名义裕量</th><th>各接地带裕量范围（mm）</th></tr></thead><tbody>'
            + ''.join(rows) + '</tbody></table></div>'
            f'<p>按不含底座、均匀实心的装配件估算。名义接地带 {s["nominal_band_mm"]:g} mm，'
            '负值表示重心投影越过支撑边界。' + detail + '</p>')


def motion_html(geometry):
    path = geometry['trajectory']
    if path['status'] == 'not_applicable':
        return '<p>本次没有需要采样的目标动作。</p>'
    out = ['<h3>目标动作与碰撞</h3>']
    if path['status'] == 'review':
        out.append('<p class=warning>目标动作待复核。' + escape(path['reason']) + '</p>')
    if path['samples']:
        out.append(f'<p>中立位到目标姿态从 {path["base_samples"]} 点加密到 {path["samples"]} 点，'
                   f'其中 {path["blocked"]} 点发生碰撞。单轴每步最大 {path["max_step_deg"]:.3g}°。'
                   '采样之间的运动仍可能发生干涉。</p>')
    if path['first_hit']:
        hit = path['first_hit']
        out.append(f'<p>首次受阻采样点 #{hit["sample"]}　' + ' / '.join(map(part, hit['pair'])) + '</p>')
    for suite, row in geometry.get('motion', {}).items():
        name = '网格与组合' if suite == 'grid' else '独立挑战'
        out.append(f'<p><b>{name}</b>　通过 {row["passed"]:,} / {row["samples"]:,}，'
                   f'原可行动作丢失 {row["lost"]} 个。</p>')
        for hit in row['first_hits']:
            out.append('<p>首碰零件　' + ' / '.join(map(part, hit['pair'])) + f'　共 {hit["blocked"]} 个姿态。</p>')
        for a in row['alternatives']:
            out.append(f'<p>单关节避让示例　{part(a["joint"])}，方位 {a["bearing_deg"]:.2f}°，'
                       f'扭转 {a["twist_deg"]:.2f}°。倾角从 {a["blocked_tilt_deg"]:.2f}° 降到 '
                       f'{a["suggested_tilt_deg"]:.2f}° 后，从中立位起 {a["samples"]} 个采样点均无碰撞。'
                       '其余关节保持中立，原受阻动作仍计为碰撞。</p>')
    if len(geometry['static']) > 1:
        out.append('<p>轨迹和站立结果仅对应 A 组主销。其他销组仅检查中立位干涉。</p>')
    return ''.join(out)
