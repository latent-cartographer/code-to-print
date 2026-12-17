"""Portable offline V4 score explorer. Reweight the current candidates, never change geometry."""
from __future__ import annotations

import base64
import json
from pathlib import Path

from adaptive_report import METRICS, PROFILES, SITES, _reason
from adaptive_scoring import METRICS as KEYS, PROFILES as PRESETS
from articulated_preview import JOINTS
from assembly_review import NAMES, WHY


def write_viewer(report, out):
    """Use only fixed local filenames and a JSON data island, never HTML from the report."""
    out = Path(out)
    selection = report["selection"]
    prefs = {k: selection[k] for k in ("profile", "weights", "density_g_cm3", "nozzle_mm", "material",
             "radial_clearance_mm", "min_hold_ratio", "allow_hardware", "required", "targets",
             "holding_nmm", "holding_evidence", "process", "search_budget") if k in selection}
    diagrams = []
    for stem, label in (("selection", "选型总览"), ("motion_preview", "关节剖面"), ("pose_preview", "组合姿势")):
        for page in range(1, 100):
            path = out / (stem + (f"_{page:02}" if page > 1 else "") + ".png")
            if not path.is_file() or path.is_symlink():
                break
            diagrams.append([label + (f" {page}" if page > 1 else ""),
                             base64.b64encode(path.read_bytes()).decode("ascii")])
    decisions = []
    for d in selection["decisions"]:
        rows = []
        for c in d["candidates"]:
            info = {k: c[k] for k in ("id", "status", "metrics", "score", "ranges_deg", "diameter_mm",
                    "measured_nmm", "gravity_nmm", "removed_mm3", "offset_from_baseline_mm") if k in c}
            rows.append(dict(info, label=JOINTS[c["type"]][1], reason=_reason(c.get("reason", ""))))
        name = d["child"]
        decisions.append(dict(name=SITES.get(name, (None, name))[1], child=name, candidates=rows,
                              selected=d["selected"], targets=d.get("target_deg", {})))
    skipped = [NAMES.get(s["landmark"], s["landmark"])+"　"+"、".join(WHY.get(x, x) for x in s["reasons"])
               for s in selection.get("skipped", [])]
    payload = dict(prefs=prefs, custom=selection.get("custom_weights", False), decisions=decisions, metrics=METRICS, names=PROFILES,
                   presets={k: dict(zip(KEYS, v)) for k, v in PRESETS.items()},
                   skipped=skipped, diagrams=diagrams, step=selection["step_deg"])
    data = json.dumps(payload, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    data = data.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    (out / "selection.html").write_text(PAGE.replace("@@DATA@@", data), encoding="utf-8")


PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>关节选型 · Code to Print V4.5</title>
<style>
*{box-sizing:border-box} body{margin:0;background:#f6f6f0;color:#183449;font:15px/1.6 system-ui,sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1370px;margin:auto;padding:28px 4% 44px}header,.row,nav{display:flex;align-items:center;gap:9px;flex-wrap:wrap}
header,.row{justify-content:space-between}header{border-bottom:2px solid #183449;padding-bottom:15px}
.brand{font-size:12px;font-weight:750;color:#08776f;letter-spacing:2px}h1,h2,p{margin:0}h1{font-size:28px}h2{font-size:18px}
p,small,summary{color:#516878;font-size:13px;overflow-wrap:anywhere}small{display:block}
button{font:inherit;border:1px solid #c9dadb;border-radius:6px;padding:6px 11px;color:inherit;background:white;cursor:pointer;font-size:14px}
button:hover{border-color:#08776f}button[aria-pressed=true],button.primary{background:#08776f;border-color:#08776f;color:white}
button:disabled{opacity:.45;cursor:default}button:focus-visible,input:focus-visible{outline:3px solid #cc893b}
.grid{display:grid;grid-template-columns:minmax(280px,35%) minmax(0,1fr);align-items:start;gap:18px;margin:18px 0}
section{padding:22px;background:#fff;border:1px solid #dae2e0;border-radius:11px;min-width:0}
nav{padding:12px 0;gap:6px}.sliders{margin:13px 0}label{display:grid;grid-template-columns:54px 1fr 54px;gap:9px;align-items:center;padding:6px 0}
input{accent-color:#08776f;width:100%;margin:0}output{text-align:right;color:#08776f;font-weight:650}
.banner{background:#e7f3ee;color:#165f59;padding:12px 14px;border-radius:6px;margin:10px 0;font-size:14px}
#joint{font-size:14px;color:#516878}#ranking{display:grid;gap:8px;margin:14px 0 18px}
.rank{display:grid;grid-template-columns:26px minmax(105px,1fr) minmax(80px,1.1fr) 56px;align-items:center;gap:8px;text-align:left;padding:10px 12px}
.rank[aria-pressed=true]{background:#edf8f5;color:#183449}.rank strong{text-align:right;font-size:17px;color:#08776f}
.track{height:8px;background:#e1e8e9;overflow:hidden;border-radius:4px}.bar{display:block;height:100%;background:#278d85}
.scores{display:grid;grid-template-columns:repeat(6,1fr);gap:6px;margin:12px 0}
.scores div{padding:8px 2px;background:#f0f4f6;text-align:center;font-size:17px;font-weight:650;border-radius:5px}
summary{cursor:pointer;font-weight:bold}details{padding-top:10px;border-top:1px solid #dce3e4;margin-top:15px}
details p{border-left:2px solid #d3a66c;margin-top:10px;padding-left:10px}code{font-size:12px}
img{display:block;width:100%;height:auto;border-radius:5px}footer{margin-top:18px}#status{font-weight:650}#targets{margin:6px 0}
@media(max-width:860px){.grid{grid-template-columns:1fr}section{padding:15px}.sliders{display:grid;grid-template-columns:1fr 1fr;column-gap:20px}}
@media(max-width:550px){.sliders{display:block}.scores{grid-template-columns:repeat(3,1fr)}.rank{grid-template-columns:18px 1fr 45px}.rank .track{display:none}}
</style></head><body><main>
<header><div><div class="brand">CODE TO PRINT　/　4.5</div><h1>关节选型试算</h1></div><p id="spec"></p></header>
<div class="banner" id="status" role="status"></div>
<p>仅对当前通过检查的候选重新排序。改变前一处关节可能影响后续装配，试算不会修改已导出的模型。下载偏好后请重新运行选型和整模检查。</p>
<div class="grid">
<section><div class="row"><h2>评分权重</h2><button id="reset">恢复导出值</button></div>
<nav id="profiles" aria-label="权重预设"></nav>
<p>滑杆调节各项相对权重，右侧百分比为归一化后的占比。</p>
<div class="sliders" id="sliders"></div>
<button id="download" class="primary">下载偏好 JSON</button>
<p style="margin-top:10px">保留材料、活动目标、实测值和限制条件。按原命令重新生成时使用 <code>--adaptive --preferences preferences-v4.json</code>，选择新输出目录并去掉旧的 <code>--profile</code>。</p>
<details><summary>怎样理解评分</summary><p>活动衡量各轴目标的覆盖程度。承重比较估算力矩和结构尺寸。实测值在最终整模上核对方向、工艺和指定余量，请看 holding_gate.json。打印考虑贴床和悬垂，接缝参考遮挡与去除量，装配考虑外购件和步骤，配合比较壁厚、槽宽和间隙与喷嘴的比例。</p><p>各项满分 100。承重与配合评分无法证明实物强度或持姿能力，仍需试印。</p></details></section>
<section><div class="row"><h2>按部位比较</h2><span id="joint"></span></div>
<nav id="sites" aria-label="选择关节"></nav><p id="targets"></p><div id="ranking"></div>
<h2 id="heading"></h2><div class="scores" id="scores"></div><p id="facts"></p>
<details id="blocked"><summary id="count"></summary><div id="rejected"></div></details>
<details id="omitted"><summary>未切分的部位</summary><div id="skipped"></div></details>
</section></div>
<section id="gallery"><div class="row"><h2>已导出的方案</h2><nav id="images" aria-label="切换原始图纸"></nav></div>
<img id="diagram" alt="选型图纸"></section>
<footer><p>试算显示选型时的单轴预筛范围。完整装配的实际数字检查结果见 motion.md。密度为实心假设，未考虑填充、磨损和长期变形。</p></footer>
<noscript>交互试算需要本地 JavaScript。也可打开 selection.md 查看静态评分。</noscript>
</main>
<script id="payload" type="application/json">@@DATA@@</script>
<script>
"use strict";
const data=JSON.parse(document.getElementById('payload').textContent);
const keys=Object.keys(data.metrics);
function normalized(weights) {
  const total=keys.reduce((sum,k)=>sum+weights[k],0);
  return total>0?Object.fromEntries(keys.map(k=>[k,weights[k]/total])):null;
}
function ranked(decision,weights) {
  return decision.candidates.filter(c=>c.status==='ok').map(c=>{
    const value=keys.reduce((s,k)=>s+c.metrics[k]*weights[k],0);
    return {...c,points:Number(value.toFixed(3))};
  }).sort((a,b)=>b.points-a.points);
}
function preferences(profile,weights) {
  return {...data.prefs,profile,weights};
}
const $=id=>document.getElementById(id);
function add(id,tag,text,cls) {
  const el=document.createElement(tag);
  if(text!==undefined)el.textContent=text;
  if(cls)el.className=cls;
  (typeof id==='string'?$(id):id).append(el);
  return el;
}
function choose(id,label,action) {
  const btn=add(id,'button',label);
  btn.onclick=action;
  return btn;
}
function mark(el,active){el.setAttribute('aria-pressed',String(active))}
const range=r=>Object.entries(r||{}).map(([k,[lo,hi]])=>k+' '+lo+'° 至 '+hi+'°').join('　');
const num=x=>Number(x.toFixed(3));
let site=0, focused=null, profile, preset, values;
const links={},knobs={};
$('spec').textContent=data.prefs.material+'　/　喷嘴 Ø'+data.prefs.nozzle_mm+' mm　/　预筛步长 '+data.step+'°';
for(const [key,label] of Object.entries(data.names))
  links[key]=choose('profiles',label,()=>setWeights(key,data.presets[key],false));
for(const k of keys){
  const label=add('sliders','label');
  add(label,'span',data.metrics[k]);
  const control=add(label,'input');
  control.type='range';control.min='0';control.max='100';control.step='0.1';
  control.setAttribute('aria-label',data.metrics[k]+'权重');
  control.oninput=()=>{preset=null;values[k]=control.valueAsNumber;focused=null;draw()};
  knobs[k]=[control,add(label,'output')];
}
const sites=data.decisions.map((d,i)=>choose('sites',d.name,()=>{site=i;focused=null;draw()}));
for(const s of data.skipped)add('skipped','p',s);
$('omitted').hidden=!data.skipped.length;
function setWeights(key,w,custom) {
  profile=key;preset=custom?null:key;focused=null;
  values=Object.fromEntries(keys.map(k=>[k,w[k]*100]));
  for(const k of keys)knobs[k][0].value=values[k];
  draw();
}
function draw(){
  const w=normalized(values);
  for(const k of keys)knobs[k][1].textContent=w?Number((100*w[k]).toFixed(1))+'%':'—';
  for(const [k,btn] of Object.entries(links))mark(btn,preset===k);
  for(const id of ['ranking','scores','rejected','heading','facts'])$(id).replaceChildren();
  $('download').disabled=!w;
  const d=data.decisions[site];
  sites.forEach((btn,i)=>mark(btn,i===site));
  $('joint').textContent=d.child;
  $('targets').textContent='目标范围　'+(range(d.targets)||'未指定');
  const bad=d.candidates.filter(c=>c.status!=='ok');
  $('blocked').hidden=!bad.length;
  $('count').textContent='未通过检查的方案（'+bad.length+'）';
  for(const c of bad)add('rejected','p',c.label+' · '+c.id+'　'+c.reason);
  if(!w){$('status').textContent='请至少保留一项非零权重，才能进行试算。';return}
  const changed=data.decisions.filter(x=>ranked(x,w)[0].id!==x.selected);
  $('status').textContent='共 '+sites.length+' 处接口，'+(changed.length?
    '试算首选与导出结果不同的有 '+changed.length+' 处　'+changed.map(x=>x.name).join('、'):'试算首选与已导出方案一致。');
  const list=ranked(d,w), active=list.find(c=>c.id===focused)||list[0];
  list.forEach((c,i)=>{
    const el=choose('ranking',undefined,()=>{focused=c.id;draw();$('ranking').children[i].focus()});
    el.className='rank';mark(el,c.id===active.id);
    add(el,'span',String(i+1).padStart(2,'0'));
    const title=add(el,'span',c.label+' · Ø'+c.diameter_mm+' mm');
    add(title,'small',c.id+(c.id===d.selected?'　已导出':'')+(i===0?'　试算首选':''));
    add(add(el,'span',undefined,'track'),'span',undefined,'bar').style.width=c.points+'%';
    add(el,'strong',c.points.toFixed(1));
  });
  $('heading').textContent=active.label+' · '+active.id+'　分项评分';
  for(const k of keys){
    const box=add('scores','div');
    add(box,'small',data.metrics[k]);add(box,'span',active.metrics[k].toFixed(1));
  }
  const axes=range(active.ranges_deg);
  const info=[axes?'预筛范围　'+axes:'固定连接'];
  if(axes)info.push('估算重力矩 '+num(active.gravity_nmm)+' N·mm',
    active.measured_nmm==null?'保持力矩未测':'实测保持力矩 '+num(active.measured_nmm)+' N·mm');
  if(active.offset_from_baseline_mm>0.01)info.push('切点偏移 '+num(active.offset_from_baseline_mm)+' mm');
  if(active.removed_mm3!=null)info.push('净体积差 '+num(active.removed_mm3)+' mm³');
  $('facts').textContent=info.join('　/　');
}
$('download').onclick=()=>{
  const weights=normalized(values);if(!weights)return;
  const file=new Blob([JSON.stringify(preferences(profile,weights),null,2)],{type:'application/json'});
  const link=add(document.body,'a');link.href=URL.createObjectURL(file);link.download='preferences-v4.json';
  link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
};
$('gallery').hidden=!data.diagrams.length;
const gallery=data.diagrams.map(([label,img],i)=>choose('images',label,()=>{
  $('diagram').src='data:image/png;base64,'+img;$('diagram').alt=label;
  gallery.forEach((btn,j)=>mark(btn,i===j));
}));
if(gallery.length)gallery[0].click();
$('reset').onclick=()=>setWeights(data.prefs.profile,data.prefs.weights,data.custom);
$('reset').click();
</script></body></html>
"""
