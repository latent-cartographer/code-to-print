"""Portable, offline evidence report. All content comes from local observations."""
from html import escape
from pathlib import Path
from urllib.parse import quote, unquote
from lxml import html
from assembly_geometry import require
from slice_check import read


def metric(row):
    if not row or 'grams' not in row:return '待切片'
    t=round(row['seconds']/60)
    return f"{row['grams']:.2f} g · {t//60} h {t%60:02d} min"


def validate_index(root):
    doc=html.fromstring((root/'index.html').read_text())
    for link in doc.xpath('//@href | //@src'):
        if link.startswith('#'):continue
        f=(root/unquote(link)).resolve()
        require(f.is_relative_to(root.resolve()) and f.is_file(),f'broken link {link}')


def report(root,data,release):
    task=read(root/'task.json')
    info=read(root/'master/dfm_report.json')
    spec=read(root/'master/effective_spec.json')
    title=escape(task.get('title') or spec.get('project_name') or task['input'])
    details=task.get('review',[])
    labels=task.get('labels',{})
    designs=data['designs']
    height=info['figure_dimensions_mm']['z']
    def link(path,text):
        p=quote(str(path))
        return f'<a href="{p}">{escape(text)}</a>'
    def card(x):
        return f'<article>{x}</article>'
    b=[]
    def emit(s):b.append(s)
    emit(f'<!doctype html><html lang="zh-CN"><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>{title} · V4.6</title>')
    emit("""<style>
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:auto;background:#f6f6f2;color:#192c38;font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;max-width:1200px;padding:0 4vw 60px}a{color:#006c6a;text-decoration:underline;text-underline-offset:4px}a:hover{color:#a34718}header{display:flex;align-items:center;justify-content:space-between;padding:24px 0;border-bottom:2px solid #1b3444;font-size:12px;font-weight:700;letter-spacing:1px}nav{display:flex;gap:16px;flex-wrap:wrap}h1,h2,h3{line-height:1.25;letter-spacing:-.02em;margin:14px 0}h1{font-size:clamp(26px,4.5vw,54px)}h2{font-size:25px;margin-top:44px}h3{font-size:17px}p{margin:10px 0}small,.muted{color:#4a606c;font-size:13px}.hero{display:grid;grid-template-columns:1fr 1.08fr;gap:22px;align-items:center;margin:32px 0}img{display:block;width:100%;height:auto;border-radius:8px}.eyebrow{color:#006860;letter-spacing:2px;font-size:12px;font-weight:700}.hero img{background:#101922}.warning{background:#ffebcf;padding:13px 16px;border-left:3px solid #b26129;border-radius:3px;color:#733711}.tiles{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:13px}article,details,.grid{background:white;border:1px solid #d9e0e0;border-radius:10px;padding:14px 18px;margin-bottom:12px}article{margin:0}details{scroll-margin-top:15px}summary{cursor:pointer;font-weight:700;padding:4px 0}summary:focus-visible,a:focus-visible{outline:3px solid #168482}table{width:100%;border-collapse:collapse;text-align:right;font-size:14px;white-space:nowrap;font-variant-numeric:tabular-nums}td,th{padding:11px 12px;border-bottom:1px solid #e6ebeb}th{color:#516470;font-size:13px}td:first-child,th:first-child{text-align:left}tbody tr:hover{background:#e6f4f0}.grid{overflow:auto;padding:2px 8px 10px}.links{display:flex;gap:15px;flex-wrap:wrap;margin:12px 0}.plate{padding:12px 0;border-top:1px solid #e2e8e5}.pill{font-size:12px;background:#e4f0ec;padding:4px 9px;border-radius:4px;color:#125e53}.inline{display:flex;gap:16px;align-items:center}.inline img{width:108px}.steps{counter-reset:k}.steps article h3:before{counter-increment:k;content:"0" counter(k) "  /  ";color:#377b72;font-size:12px;letter-spacing:1px}
@media(max-width:700px){.tiles,.hero{grid-template-columns:1fr}header{align-items:flex-start;gap:16px;flex-direction:column}.inline img{width:74px}body{padding:0 14px 30px}}@media print{.hero,.tiles{display:block}article,details{break-inside:avoid}nav{display:none}.grid{overflow:visible}td,th{padding:5px;font-size:10px}}
</style><body><header>CODE TO PRINT　/　4.6<nav><a href="#models">方案</a><a href="#plates">分盘</a><a href="#acceptance">验收</a></nav></header>""")
    if release.get('delivery'):
        b[-1]=b[-1].replace('<nav>','<nav><a href="#delivery">最终交付</a>')
    elif release.get('revision'):
        b[-1]=b[-1].replace('<nav>','<nav><a href="#revision">选用方案</a>')
    emit(f'<section class=hero><div><div class=eyebrow>数字样机　/　含对照盘共切片 {release["sliced"]} / {release["plates"]} 盘</div><h1>{title}</h1>')
    emit(f'<p>{height:g} mm 主体高度　·　{escape(info["printer"])}　·　{info["nozzle_mm"]} mm 喷嘴<br>{escape(info["material"])}　·　{info["density_g_cm3"]} g/cm³　·　层高 {info["process"].get("layer_height_mm","待定")} mm</p>')
    emit('<p class=warning>实验交付。实物清理、附着、试装及承重尚待验证，请勿直接批量打印。</p>')
    emit('<div class=links>'+link('master/dfm_report.json','母版检查')+link('master/effective_spec.json','生效规格')+link('task.json','任务清单')+'</div></div>')
    emit('<a href="master/qa_contact_sheet.png"><img src="master/qa_contact_sheet.png" alt="六视角与悬垂检查"></a></section>')
    if release.get('delivery'):
        d=release['delivery']
        emit(f'<h2 id=delivery>最终交付 · {len(d["plates"])} 盘</h2>')
        emit('<p>以下为本次选用工程。后文保留母模、重切阶段和历史候选供对照。打印前检查支撑能否取出，试装后再判断松紧。</p>')
        if d['review']:emit('<p class=warning>待复核　'+escape(' · '.join(d['review']))+'</p>')
        geometry=read(root/'delivery/geometry.json')
        if 'standing' in geometry:
            from report46 import standing_html,motion_html
            uncertain=task.get('requested')==['auto'] and read(root/'routing.json')['decision']['review']
            emit(standing_html(geometry['standing'],geometry['base']['status']=='passed',uncertain=uncertain))
            emit(motion_html(geometry))
        if (root/'delivery/posture.csv').is_file():
            emit('<div class=links>'+link('delivery/posture.csv','最终件持姿实测表')+
                 link('delivery/posture-context.json','零件、销组与工艺指纹')+'</div>')
            emit('<p class=muted>请按所用销组另存到包外填写。候选件和旧盘的测量不计入最终件。</p>')
        for k,v in d['plates'].items():
            emit(card(link('delivery/'+v['file'],v['file'])+'　'+metric(v)+'　'+link('delivery/'+k+'/paths.json','局部走线')+'　'+link('delivery/'+k+'/first_layer.png','首层')))
        emit('<p>'+link('delivery/fit.json','接头设计')+'　'+link('delivery/geometry.json','复装与动作')+'　'+link('delivery/summary.json','交付记录')+'</p>')
        if read(root/'delivery/fit.json').get('pin_groups',{}).get('B'):
            emit('<p>先用 A 组实心销，松动再换 B 小孔销或 C 大孔椭圆销。每次整组使用，保留 D 形孔平边的夹紧弹片。清除窝口浅支撑，保留内部卡爪。</p>')
    if (root/'routing.json').is_file():
        route=read(root/'routing.json')
        why=route['decision']
        final=read(root/'final/assembly-review.json')
        emit('<h2>原图、形体与最终装配</h2>')
        emit('<p>'+escape(why['family'])+'　·　'+escape(why['reason'])+'　·　'+link('routing.json','截面与支点记录')+'</p>')
        if task.get('inspection_required'):
            info_in=read(root/'source/intake.json')
            emit('<p>此模型由单张参考图推定，无法从原图确认的背面、内部和尾根属于重建结果。原图特征经视觉检查，表面与接地另经程序测量。重建来源为 '+escape(task['engine'])+'。</p>')
            emit('<div class=links>'+''.join(link('source/'+k,v) for k,v in [
                 (info_in['source'],'原始素材'),('observed.json','原图特征'),(info_in['hero']+'/anatomy.png','局部检查'),
                 (info_in['sheet']+'/image.png','四视图'),(info_in['sheet']+'/projection.json','视图一致性'),
                 (info_in['mesh']+'/fidelity.json','网格检查'),('intake.json','历次判定')])+
                 link('final/fidelity.json','成品还原度')+link('final/result.json','装配复核')+'</div>')
            emit('<p>'+escape(read(root/'final/result.json')['note'])+'</p>')
        if final.get('rest_projection'):
            emit(f'<p>母模与中立位复装在同一坐标系下的十个投影，最低轮廓交并比 {final["rest_projection"]["min_iou"]:.2%}。这项检查无法反映表面纹理和隐藏结构。</p>')
        names={'appearance':'完整外形','fixed':'固定装配','motion':'可动装配','base':'底座','seams':'关节重切','video':'展示'}
        for item,row in task.get('goal_status',{}).items():
            state={'geometry_checked':'几何已导出','blocked':'未通过','review':'请复核','not_selected':'未选用'}.get(row['state'],row['state'])
            emit('<p>'+escape(names.get(item,item))+'　'+escape(state)+'　'+escape(row.get('reason',''))+'</p>')
        views=[('views3d','母模'),('assembled','复装'),('posed','动作')]
        emit('<div class="tiles steps">'+''.join(card('<a href="final/'+k+'/orthographic.png"><img src="final/'+k+
             '/front_left.png" alt="'+v+'">'+v+' · 查看十二角度</a>') for k,v in views if (root/'final'/k).exists())+'</div>')
        emit('<p>演示姿态按导出的刚性变换显示。均匀实心重心投影仅供筛查，实打结构、磨损和保持力另测。'+
             link('final/assembly-review.json','支撑面与姿态记录')+'</p>')
        for k,rec in ({} if release.get('delivery') else release.get('native',{})).items():
            emit('<p>'+link('native/'+rec['geometry']['file'],'下载 A1 可编辑工程 · '+final['design'])+'　'
                 +metric(rec)+'　'+link('native/'+k+'/first_layer.png','首层')+'　'+link('native/'+k+'/slice.json','工程重切结果')+'</p>')
    if release.get('status')=='partial':
        emit('<p class=warning>仅部分目标完成。请检查未通过项目，不能用单件或固定分件代替未通过的可动方案。</p>')
    if release.get('revision') and (root/'revision/plates.json').is_file():
        emit('<p>上方为母模规格。下方单件层高按各自工程文件与实际切片记录执行。</p>')
    if release['geometry']!='checked' and (root/'routing.json').is_file() and why['family']=='supported-body':
        emit('<p class=warning>该模型使用连续底面支撑，独立足部对齐检查不适用。请查看支撑面记录并实测放置情况。</p>')
    elif release['geometry']!='checked':
        emit('<p class=warning>足部接触无法确认，请人工复核底面和支撑工况。</p>')
    if release.get('automatic',{}).get('status')=='review':
        emit('<p class=warning>自动重切未通过。以下是初筛候选，请勿把它们当作已通过的改件。'
             +escape(release['automatic']['reason'])+'　'+link('automatic.json','检查记录')+'</p>')
    elif task.get('seam_mode')=='unavailable':
        emit('<p class=warning>缺少几何检查工具，未运行自动重切和姿态保留检查。</p>')
    if release.get("revision"):
        from revision_report import section
        if release.get('delivery'):emit('<details><summary>优化前的重切对照和试件</summary>')
        emit(section(root,link))
        if release.get('delivery'):emit('</details>')
    if details:
        emit('<div class="tiles steps">'+''.join(card(f'<h3>{escape(h)}</h3><p>{escape(t)}</p>') for h,t in details)+'</div>')
    emit('<h2 id=models>方案比较</h2><p>以下为正式件单次切片估算，试件单列。支撑按相对挤出量和材料密度估算，已包含在总耗材内。各套件单独选择。</p>')
    emit('<div class=grid><table><thead><tr><th>方案与下载</th><th>件数</th><th>可动</th><th>总耗材与时间</th><th>支撑估算</th><th>近床截面越界件数</th></tr></thead><tbody>')
    def tableline(label,key,parts,moving,main,count):
        s=f"{main['support_g_est']:.2f} g" if main and 'support_g_est' in main else '—'
        emit(f'<tr><td><a href="#d{key}">{escape(label)}</a></td><td>{parts}</td><td>{moving}</td><td>{metric(main)}</td><td>{s}</td><td>{count}</td></tr>')
    for i,row in enumerate(data['plates']['master']):
        name=Path(row['plate']).name
        label='一体带座' if 'merged' in name else '分体带座' if 'separate' in name else '底座单盘' if 'base_for_painting' in name else '主体母模'
        tableline(label,'master'+str(i),len(info['artifacts'][name]['objects']),0,row,'—')
    for key,v in designs.items():
        tableline(key+' · '+labels.get(key,{'U':'整件无底座','F':'固定装配'}.get(key,'分件方案')),key,
                  v['parts'],len(v['moving']),v['main'],len(v['COM_outside']))
    emit('</tbody></table></div><p class=muted>越界指打印朝向下，几何重心投影位于离床 0.10 mm 截面凸包外。未计支撑和边裙，表中 0 也不能证明附着良好。时间不含拆支撑、装配与涂装。</p>')
    if (root/'search.json').exists():
        for key,v in read(root/'search.json')['rejected'].items():
            emit(f'<p class=warning>{escape(key)} 未导出　{escape(v["reason"])}</p>')
    emit('<h2 id=plates>分盘与试配</h2><p>活动件依次试打通用试片、同向局部试件，再考虑主体。3MF 按毫米和 100% 比例打开，保留原朝向。首层图深蓝为模型、灰蓝为边裙、橙色为支撑，圆弧以弦近似。点击缩略图放大。</p>')
    if info.get('preset_template'):emit(link('master/slicer_presets/'+info['preset_template'],'下载本次匹配的工艺预设'))
    def plate(row):
        role={'main':'正式盘','fit':'通用试片','local_fit':'同向局部试件'}[row['kind']]
        photo=extra=''
        if 'report' in row:
            png=quote(str(Path(row['report']).with_name('first_layer.png')))
            photo=f'<a href="{png}"><img loading=lazy src="{png}" alt="首层路径"></a>'
            extra='　'+link(row['report'],'切片证据')+'　'+escape(' '.join(row['flags']))
        emit(f'<div class="plate inline">{photo}<div><b>{role}</b>　{metric(row)}<p>{link(row["plate"],Path(row["plate"]).name)}{extra}</p></div></div>')
    for i,row in enumerate(data['plates']['master']):
        emit(f'<details id=dmaster{i}><summary>{escape(Path(row["plate"]).name)}</summary>')
        plate(row)
        emit('</details>')
    for key,v in designs.items():
        folder='kits/'+key+'/'
        emit(f'<details id=d{key}><summary>{key}　{escape(labels.get(key,""))}　{metric(v["main"])}</summary>')
        if v['moving']:
            emit(f'<p>关节保持力矩　{escape(v["holding"])}　·　目标姿势站立筛查　{escape(v["standing"]["pose"])}</p>')
        if v['flat_lt_1']:emit('<p class=warning>平面贴床小于 1 mm²，检查局部附着与支撑　'+escape('、'.join(v['flat_lt_1']))+'</p>')
        links=[('pose_preview.png','姿势'),('pose.glb','姿势 GLB'),('assembly.md','装配次序'),('selection.html','关节选型'),
               ('motion.md','活动范围'),('physical_review.md','站立和附着'),('measurement_template.json','力矩表'),
               ('fit/fit.md','通用试片说明'),('local_fit/fit.md','同向试件说明'),('assembly.json','几何记录')]
        emit('<div class=links>'+''.join(link(folder+f,t) for f,t in links if (root/folder/f).is_file())+'</div>')
        for row in data['plates'][key]:plate(row)
        emit('</details>')
    if (root/'visible-screen.json').is_file():
        need=[k for k,s in release.get('surface_review',{}).items() if s=='review']
        emit('<p>'+link('visible-screen.json','原方案可见表面初筛')+'　需复核方案　'+escape('、'.join(need) or '无')+'</p>')
    if release.get('surface_screen')=='not_performed':
        emit('<p class=warning>本次未执行可见表面初筛，需另行复核。</p>')
    emit('<h2 id=acceptance>验收依据</h2>')
    if info.get('socket_path'):
        s=info['socket_path']
        emit(f'<p>分体脚槽垂直装入采样 {s["readback"]["samples"]} 处，补切前干涉 {s["before"]["hits"]} 处，回读后 {s["readback"]["hits"]} 处。离散采样未覆盖打印收缩与手工装配误差。</p>')
    if release['video']=='decoded':
        emit('<h3>未分件母模展示</h3>')
        videos=read(root/'video/validation.json')['files']
        emit('<div class=tiles>'+''.join(card('<h3>'+link('video/'+v['path'],k+' 展示视频')+'</h3>'+
            f'<p>{v["width"]} × {v["height"]}　{v["fps"]:g} fps　{v["frames"]} 帧</p>'+
            f'<img loading=lazy src="video/out/contact_sheet_{k}.png" alt="构图预览">') for k,v in videos.items())+'</div>')
    emit('<div class=links>')
    for f,t in [('posture.csv','全部方案持姿记录空表'),('release.json','逐盘验收'),('comparison.json','比较数据'),('cleanup.csv','实测记录空表'),
                ('video/validation.json','解码核验'),('views/views_preview.png','四视图'),('views/anatomy_qa_grid.png','局部抽查'),
                ('inputs/E-orientation.json','朝向筛选'),('evidence/experiments.json','工艺对照'),('evidence/regression.json','回归记录'),
                ('README.md','使用说明')]:
        if (root/f).exists():emit(link(f,t))
    emit('</div><p class=muted>展示视频来自数字模型。每盘记录中的切片时间和耗材为软件预测。实测表请另存到包外填写。</p>')
    emit("""<script>function go(){let e=document.getElementById(location.hash.slice(1));if(e?.tagName==='DETAILS'){e.open=true;e.scrollIntoView()}} addEventListener('hashchange',go);go()</script></body></html>""")
    (root/'index.html').write_text('\n'.join(b),encoding='utf8')
    validate_index(root)
