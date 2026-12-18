"""Human-readable print and posture evidence for one selected assembly."""
from html import escape

from posture import contexts,csv_text
from revision_core import read

PART={'head':'头部','upper_arm_neg_x':'活动上臂','hand_neg_x':'手掌','torso':'躯干',
      'body':'下身主体','shin_neg_x':'小腿（−X）','shin_pos_x':'小腿（+X）'}
JOINT={'head':'颈部','upper_arm_neg_x':'活动肩','hand_neg_x':'手腕'}
JOB={'full':'整套人物','reprint':'补打','samples':'通用与同向试件','base':'独立脚槽底座','previous':'上次补打盘'}
METHOD={'flat':'原平切','spherical':'同心球面','contour':'沿原轮廓选切口','inset':'内移球面','trial':'已有试验参数','combined':'分关节组合后整模复验','clear_child':'活动侧让位','clear_parent':'固定侧让位'}
RESULT={'selected':'选用','eligible':'备选','rejected':'淘汰','reference':'旧版基准'}


def names(items):
    return '、'.join(PART.get(n,'定位销 '+n[-2:] if n.startswith('pin_') else n) for n in items) or '无'


def metric(stage):
    mins=round(stage['seconds']/60)
    return f"{stage['grams']:.2f} g · {mins//60} 小时 {mins%60:02d} 分"


def overview(d):
    cfg=read(d/'profile.json')
    c=read(d/'candidates.json')
    search=read(d/'search.json')
    cur=c[search['winner']]
    rows=[]
    for n,s in cur['visible']['regions'].items():
        old=c['flat']['visible']['regions'][n]['percent']
        new=s['percent']
        rows.append((JOINT.get(n,n),f"{old['retreated']:.2f}%",f"{new['retreated']:.2f}%",
                     f"{new['forward']:.3f}%",f"{new['new_outline']:.3f}%",f"{cur['landmarks'][n]['shift_mm']:.3f}"))
    stages=read(d/'plates.json') if (d/'plates.json').is_file() else {}
    return cfg,c,search,cur,rows,stages


def method_name(name):
    if name.startswith('repair'):return '局部修正 '+name[6:]
    return METHOD.get(name,name)


def automatic_notes(d,cfg,cur,search):
    lines=[]
    if (d.parent/'automatic.json').is_file():
        record=read(d.parent/'automatic.json')
        source='只传入原始三维文件。' if record['raw_only'] else '保留指定输入和约束。'
        lines.append(source+'程序按母模截面、喷嘴与层高选择切口。没有沿用其他项目的试装数据。')
        contacts=[f'{JOINT.get(n,n)} {v["land_gap_mm"]:g} mm' for n,v in cfg['ball_joints'].items()
                  if 'land_gap_mm' in v]
        if contacts:
            lines.append('球窝内侧四处接触面的设计径向间隙为'+'、'.join(contacts)+'。请用同向试件确认手感，'
                         '打印误差可能使其偏松或偏紧。')
    if (d/'clearance.json').is_file():
        details=read(d/'clearance.json')
        for n,record in details['final']['links'].items():
            mark=details['initial']['links'][n]['minimum_mm']
            line=(f"{JOINT.get(n,n)}的 {len(record['witnesses'])} 个冲突复验姿态，"
                  f"局部外侧最小设计间隙由 {mark:.3f} mm 变为 {record['minimum_mm']:.3f} mm。")
            if n in details['relief']:
                e=details['relief'][n]
                line+=f"在{PART.get(e['part'],e['part'])}局部去除 {e['removed_mm3']:.2f} mm³，保留接口保护区。"
            line+=(f"测量范围距球心 {record['inner_mm']:.2f} 至 {record['outer_mm']:.2f} mm，"
                   f"读数上限 {details['final']['search_cap_mm']:g} mm。与球窝内的配合间隙分开看。")
            lines.append(line)
        if details['status']=='unresolved':
            lines.append('局部外侧间隙小于建议值。沿用了指定的接头配置，试装时请重点检查。')
    route=cur.get('repair',{})
    if route.get('method')=='clearance':
        lines.append('复算几何后选择'+method_name(search['winner'])+'，再对输出件完整复验。')
        route=read(d/'candidates.json')[route['parent']].get('repair',{})
    if route.get('method')=='per_link':
        lines.append('、'.join(JOINT.get(n,n)+'采用'+method_name(k)
                      for n,k in route['sources'].items())+'。组合后重新检查整套装配。')
    elif route.get('method')=='swept_radius':
        lines.append(f'根据碰撞位置重新计算切口。最远冲突点距球心 {route["contact_mm"]:.3f} mm。')
    else:
        lines.append('选用方案为'+method_name(search['winner'])+'。')
    return lines


def checks(d,cur):
    g=cur['grid']
    h=cur['challenge']
    rechecked=sum(len(v['samples']) for v in read(d/'recovered.json').values())
    return (f'主测试 {g["samples"]:,} 组，有效 {g["passed"]:,} 组。原可行的 {g["retained"]:,} 组全部保留。'
            f'另测 {h["samples"]:,} 组非网格角度，有效 {h["passed"]:,} 组，原可行的 {h["retained"]:,} 组全部保留。'
            f'被淘汰方案暴露的 {rechecked:,} 组回退姿态均对最终件重新做了实体求交。'
            f'目标动作沿途检查 {cur["pose"]["samples"]} 个位置。离散抽样无法涵盖所有连续路径。')


def guides(root):
    d=root/'revision'
    cfg,c,search,cur,rows,stages=overview(d)
    delta=cur['reuse']
    g=cur['grid']
    labels=[x['label'] for group in ('ball_joints','swivels') for x in cfg.get(group,{}).values() if x.get('label')]
    lines=['# Code-to-Print 4.6 ｜ 分件、切片与试装','',
           f'来源为 {cfg["design"]} 方案。{"接头组合为"+" / ".join(labels)+"。" if labels else ""}'
           '从未切母模重新分件，未加领圈或外罩。实物持姿、装配手感和耐久性均待测。','']
    if (root/'delivery/summary.json').is_file():
        lines+=['**对照盘**　以下设置与实测表只对应重切中间件。最终零件和复用判断请以[交付清单](../delivery/summary.json)为准。','']
    lines+=automatic_notes(d,cfg,cur,search)+['']
    if (root/'automatic.json').is_file():
        lines+=['[自动选型记录](../automatic.json) · [本次生成的参数](profile.json)','']
    if 'reprint' in stages:
        lines+=['## 先确认手上的旧件','',
                f'旧整盘工程 SHA-256 为 {read(d/"prior.json")["project_sha256"]}。'
                '只有旧件来自这盘、按原比例和朝向打印，且接口未改动时，才按下面的清单补打。'
                '先确认没有已经换过这些件。若手里是早期整体打印或其他接口版本，选择整套人物。','',
                f'- 补打 {len(delta["reprint"])} 件，{names(delta["reprint"])}。',
                f'- 复用 {len(delta["reuse"])} 件，{names(delta["reuse"])}。','',
                '[旧盘回读](prior.json) · [零件差异和混装接口](changes.json)','']
        if (d/'previous-reprint.json').is_file():
            prev=read(d/'previous-reprint.json')
            match='已核对形状、打印方向和工艺。已打过这盘且实物无损的，可以继续用，无需因版本号再打一次。' if prev['compatible'] else '与本次选用件未能完全匹配，请勿直接替代。'
            lines+=['**上次的补打盘**　'+match,'','[上次补打盘对照](previous-reprint.json)　'+prev['previous_sha256'],'']
    elif not search['on_prior_project']:
        lines+=['未提供可核验的旧盘，仅作方案差异比较，不建议混用旧件。','']
    if stages:
        ev=read(d/'slicing/full/slice.json')
        s=ev['settings']
        lines+=['## A1 打印配置','','在 Bambu Studio 中作为项目打开，保持 100% 比例、方向和各对象工艺。'
                '选择自己的耗材槽和实际热床板，再切片。下面是本次软件预估，不含拆支撑、装配与涂装。','',
                '| 单盘用途 | 对象数 | 耗材与时间 | 检查 |','|---|---:|---|---|']
        for k,v in stages.items():
            lines.append(f'| [{JOB[k]}](plates/{v["file"]}) | {len(v["parts"])} | {metric(v)} | '
                         f'[首层](slicing/{k}/first_layer.png) · [切片](slicing/{k}/slice.json) · [对象路径](slicing/{k}/deposition.json) |')
        overrides='、'.join(f'{PART.get(n,n)} {v:g} mm'for n,v in stages['full']['layer_overrides'].items())
        lines+=['',f'- {ev["slicer"]}，Bambu Lab A1，0.4 mm 喷嘴，PLA。首层 {s["initial_layer_print_height"]} mm，'
                f'常规层 {s["layer_height"]} mm。单件覆盖为 {overrides or "无"}。同向试件沿用对应零件的设置。',
                f'- {s["wall_loops"]} 道墙，顶层 {s["top_shell_layers"]} 层、底层 {s["bottom_shell_layers"]} 层，'
                f'填充 {s["sparse_infill_density"]} {s["sparse_infill_pattern"]}，接缝 {s["seam_position"]}。',
                f'- 支撑 {s["support_type"]} / {s["support_style"]}，阈值 {s["support_threshold_angle"]}°，'
                f'接触面上下间距 {s["support_top_z_distance"]} / {s["support_bottom_z_distance"]} mm，'
                f'XY 间距 {s["support_object_xy_distance"]} mm。边裙 {s["brim_type"]}，宽 {s["brim_width"]} mm，间距 {s["brim_object_gap"]} mm。',
                '- 逐层看首层、悬空区和内腔。球窝开口、分瓣、轴头和内环槽不能留支撑。清理时保留触点。']
        if any('timelapse' in x.get('msg','') for x in ev['warnings']):
            lines+=['- 切片器提示传统延时摄影不可用。打印时关闭传统延时摄影。这里的影片为离线数字预演。']
        for k in ('full','reprint'):
            if k not in stages:continue
            obs=read(d/'slicing'/k/'deposition.json')
            near=[JOINT.get(v['joint'],v['joint'])+' / '+PART.get(v['part'],v['part']) for v in obs['support_near_joints'] if v['near']]
            if near:lines.append(f'- {JOB[k]}盘的支撑路径接近{"、".join(near)}。邻近计数不能证明堵孔或可拆性。')
        stand=read(d/'parts/physical_review.json')['standing']
        if stand['stance']=='biped' and any(stand[k]['status']!='within' for k in ('rest','pose')):
            lines+=['','**不保证独立站稳。** 当前结果对脚底接触范围敏感，展示时建议用配套底座或支架。']
        lines+=['','[同向局部试配](parts/local_fit/fit.md) · [站立与附着](parts/physical_review.md) · [试片对应零件](samples.json)','']
    lines+=['## 外观与动作','',
            f'以原位母模为基准，视角为 {cfg["views_deg"]}°，间距 {cfg["pitch_mm"]} mm。'
            f'沿视线后退超过 {cfg["depth_mm"]} mm 或透空计入后退比例。外壳分界设计间隔 {cfg["external_gap_mm"]} mm。'
            '比例只反映指定视角的局部投影，不能直接换算为缝宽、摩擦量或总表面积。','',
            '| 区域 | 旧后退 | 新后退 | 新前凸 | 新轮廓 | 轴心移动 mm |','|---|---:|---:|---:|---:|---:|']
    lines+=['| '+' | '.join(row)+' |'for row in rows]
    lines+=['','![原位和动作对照](appearance.png)','','![局部偏差](seams.png)','',
            checks(d,cur),'','[已复验的冲突样本](recovered.json) · [外侧距离](clearance.json) · [观察方向和装配记录](appearance.json)',
            '', '[分件与淘汰详情](candidates.json) · [轴心与动作](pose.json) · [同源清单](identity.json)','',
            '## 装配与实测','','先干装，确认固定接口方向。若有定位销，两端分别试配。装好手掌再测肩部，排除甲片、躯干或支架托住手臂。'
            '压入需要蛮力、出现白痕或裂纹时先停下，检查残料和尺寸。','']
    a=read(d/'parts/assembly.json')
    for cut in a['cuts']:
        joint=cut['joints'][0]
        lines+=['- '+names([cut['parent']])+' → '+names([cut['child']])+'，'+joint['type']+'。'+joint.get('assembly_note','核对方向后沿轴线试装。')]
    if stages:
        ctx=contexts(root)
        lines+=['','选择实际打印盘对应的表，复制到包外填写。表中前四列保持不变。']
        for k in ('full','reprint','previous'):
            sub={key:v for key,v in ctx.items() if key[0]=='revision-'+k}
            if not sub:continue
            (d/f'posture-{k}.csv').write_text(csv_text(sub),encoding='utf-8-sig')
            lines+=[f'- [{JOB[k]}持姿记录](posture-{k}.csv)']
        p=cfg['pose_test']
        lines+=['','| 部位 | 按实心模型估算的力臂 mm | 本项目起滑力矩目标 N·mm |','|---|---:|---:|']
        for n,r in cur['pose']['load'].items():
            lines+=[f'| {JOINT.get(n,n)} | {r["lever_mm"]:.2f} | {r["required_nmm"]:.3f} |']
        lines+=['','目标由实心估算及方案余量给出。实际填充、后处理和材料会改变负载，实测起滑力矩另填。'
                '已完成切片不代表测得阻尼。','',
                '1. 标记样本、耗材料号、处理方式、带时区时间。原样填写 none 或仅清支撑。打磨、加胶和衬垫另记样本。',
                '2. 分开记是否扣住、能否顺畅转动、是否无外物托住，填是或否。把躯干固定，侧拍，按同一角度基准读数。',
                f'3. 肩部尽量抬平，记录手扶、松手瞬间和 {p["delay_s"]} 秒后三个角度及实际秒数。若手一松就落，照实记录。',
                f'4. 往复 {p["cycles"]} 次再做同样的测量，从这次手扶角起算，记录 {p["long_hours"]} 小时后的读数。'
                f'本轮建议漂移上限 {p["drift_limit_deg"]}°。未做的项目留空，实测为零才填 0。',
                '5. 前四列后依次是耗材料号、处理、样本编号、测试时间、扣入、转动、无外托、实测力矩、手扶角、松手角、等待秒数、延时角、循环次数、循环后四个同类数据、长测小时、长测角、备注。',
                '', '将包外实测表交给 ctp posture KIT --csv filled.csv --out observations.json 核验。','']
    if (d/'film/qa.json').is_file():
        lines+=['## 数字预演','','喷头特写按当前盘路径运动，全盘延时隐藏喷头。成品按装配变换展示。补打版成品需与复用件合装。','']
        for k,v in read(d/'film/qa.json')['media'].items():
            lines.append(f'- [{JOB.get(k,"成品展示")}](film/{v["file"]})')
        lines+=['','[影片核验](film/qa.json) · [镜头与几何来源](film/sources.json)']
    (d/'README.md').write_text('\n'.join(lines)+'\n',encoding='utf8')


def section(root,link):
    d=root/'revision'
    cfg,c,search,w,rows,stages=overview(d)
    g=w['grid']
    comparison=(root/'delivery/summary.json').is_file()
    heading='重切设计对照' if comparison else '本次选用的分件方案'
    out=[f'<h2 id="revision">{heading}</h2>',
         '<div class=links>'+link('revision/README.md','打印配置与试装说明')+link('revision/identity.json','文件与装配清单')+
         link('revision/changes.json','零件差异')+link('revision/candidates.json','候选与淘汰详情')+'</div>']
    if (root/'automatic.json').is_file():
        out+=['<div class=links>'+link('automatic.json','自动选型')+link('revision/profile.json','本次生成的参数')+
              link('revision/recovered.json','冲突复检')+link('revision/clearance.json','外侧距离')+'</div>']
        if comparison:
            out+=['<p>此处为接头优化前的候选盘。请在顶部查看最终交付。</p>']
        elif stages:
            out+=['<p>首次打印整套人物请选择 '+link('revision/plates/'+stages['full']['file'],'整套人物工程')+
                  '。本次未校验旧盘，不建议混装旧件。</p>']
        else:
            out+=['<p>此包只做几何检查。选用的单件 STL 位于 revision/parts，尚未完成选用件的原生切片。</p>']
    out+=['<p>'+escape(line)+'</p>' for line in automatic_notes(d,cfg,w,search)]
    out+=['<a href="revision/appearance.png"><img src="revision/appearance.png" alt="按实际装配位置对照原位与动作"></a>']
    if not comparison and 'reprint' in stages:
        delta=w['reuse']
        out+=['<p><b>已打过匹配的旧整盘</b>　补打 '+escape(names(delta['reprint']))+'。复用 '+escape(names(delta['reuse']))+'。'
              '请核对'+link('revision/prior.json','旧项目指纹')+'。首次打印选整套，底座单独选。</p>']
    if not comparison and (d/'previous-reprint.json').is_file() and read(d/'previous-reprint.json')['compatible']:
        out+=['<p>已打印过'+link('revision/previous-reprint.json','上次匹配的补打盘')+'且实物完好，可继续使用。'
              +link('revision/posture-previous.csv','下载对应的旧盘持姿表')+'</p>']
    if stages:
        out+=['<div class="tiles">']
        for k,stage in stages.items():
            f='revision/slicing/'+k+'/'
            out+=['<article><h3>'+link('revision/plates/'+stage['file'],JOB[k]+' · '+str(len(stage['parts']))+' 件 ↗')+
                  '</h3><p>'+metric(stage)+'</p><a href="'+f+'first_layer.png"><img loading=lazy src="'+f+
                  'first_layer.png" alt="首层路径"></a><div class=links>'+link(f+'slice.json','实际切片')+
                  link(f+'deposition.json','分层与支撑')+(link(f'revision/posture-{k}.csv','持姿表') if k in ('full','reprint') else '')+
                  '</div></article>']
        out+=['</div><p class=warning>实物持姿与站立均待验证。请先检查球窝和轴槽附近支撑。'
              '只下载所需的盘，下面的其他方案用于比较。</p>']
    out+=['<div class=grid><table><thead><tr><th>局部区域</th><th>旧后退</th><th>新后退</th><th>新前凸</th><th>新轮廓</th><th>球心移动 mm</th></tr></thead><tbody>']
    out+=['<tr>'+''.join('<td>'+escape(x)+'</td>' for x in row)+'</tr>' for row in rows]
    out+=['</tbody></table></div>',f'<p>指定视角下，沿视线后退超过 {cfg["depth_mm"]} mm 或透空的局部比例。'
          +escape(checks(d,w))+'</p>',
          '<a href="revision/seams.png"><img src="revision/seams.png" alt="母模、旧件、新件可见表面对照"></a>',
          '<details><summary>查看选型依据</summary>']
    for key,row in c.items():
        reason=row.get('reason','')
        if row.get('grid',{}).get('lost'):reason=f'丢失 {row["grid"]["lost"]} 组原有动作'
        if row.get('challenge',{}).get('lost'):reason=f'非网格角度丢失 {row["challenge"]["lost"]} 组原有动作'
        if 'insufficient exterior movement' in reason:reason='外侧余量不足'
        if 'multiple shells' in reason:reason='切口产生不相连的壳体'
        if key=='flat' and row['violations']:reason='局部后退或前凸超出本次限值'
        out+=['<p>'+escape(method_name(key)+'　·　'+RESULT.get(row['status'],row['status'])+'　'+reason)+'</p>']
    out+=['</details>']
    if (d/'film/qa.json').is_file():
        out+=['<h2>打印与成品预演</h2><p>喷嘴特写对应实际切片路径。成品采用同一装配。影片为数字模拟。</p><div class=tiles>']
        for k in ('full','reprint','showcase'):
            f='revision/film/A1-v4.6-'+k
            if (root/(f+'.mp4')).is_file():
                out+=['<article><h3>'+link(f+'.mp4',JOB.get(k,'成品展示')+' ↗')+'</h3><a href="'+f+
                      '.jpg"><img loading=lazy src="'+f+'.jpg" alt="成片抽帧"></a></article>']
        out+=['</div><div class=links>'+link('revision/film/qa.json','成片校验')+link('revision/film/sources.json','镜头来源')+'</div>']
    out+=['<hr><p class=warning>以下保留初筛各方案与母模，供横向比较。补打请使用本页上方的分件方案。</p>']
    return '\n'.join(out)
