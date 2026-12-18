"""Bind dry-fit observations to one released configuration. Never edit the sealed package."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import io
import json
import math
from pathlib import Path
import sys

from assembly_geometry import keys,number,positive,require
from revision_core import digest,identity,read

DEFAULT=dict(cycles=30,delay_s=60,long_hours=8,drift_limit_deg=5)
FIELDS=['kit','joint','fingerprint','target_nmm','material_lot','postprocess','sample_id',
        'tested_at','latches','rotates','free_of_external_stop','measured_nmm',
        'supported_deg','released_deg','delay_s','delayed_deg','cycles',
        'after_cycles_supported_deg','after_cycles_released_deg','after_cycles_delay_s',
        'after_cycles_delayed_deg','long_hours','long_deg','notes']
VERDICTS=['latch','motion','release','short','wear','long','torque']


def validate_protocol(p):
    keys(p,DEFAULT)
    require(type(p['cycles']) is int and 1<=p['cycles']<=1000000,'invalid cycle target')
    for k in ('delay_s','long_hours','drift_limit_deg'):
        positive(p[k],k)
    require(p['long_hours']*3600>p['delay_s'] and p['drift_limit_deg']<90,'invalid drift test')


def _delivery_contexts(root):
    """The final load is taken from the read-back parts, never the revision or a candidate."""
    dest=root/'delivery'
    if not (dest/'summary.json').is_file():return {}
    summary=read(dest/'summary.json')
    task=read(root/'task.json')
    schema={'4.5':1,'4.6':2}.get(task.get('workflow'))
    require(schema and summary['schema']==schema and task['source_sha256']==summary['source_sha256'],
            'posture delivery does not match the task')
    if not summary['plates']:return {}
    require(summary['geometry_sha256']==digest(dest/'geometry.json') and
            summary['fit_sha256']==digest(dest/'fit.json') and
            summary['assembly_sha256']==digest(dest/'parts/assembly.json'),'stale delivery geometry')
    geometry=read(dest/'geometry.json')
    target=geometry.get('target',{})
    loads=target.get('load',{})
    if not loads:return {}  # rigid assemblies and unsupported hinges
    prefs=read(root/'master/preferences.json')
    protocol=(task.get('revision') or {}).get('pose_test',DEFAULT)
    validate_protocol(protocol)
    plates={}
    for k,r in summary['plates'].items():
        require(Path(k).name==k and k.startswith('plate_'),'invalid delivery plate')
        path=dest/k/'slice.json'
        sliced=read(path)
        require(digest(path)==r['evidence']['slice.json'] and sliced['status']=='sliced' and
                sliced['source_sha256']==r['sha256'] and sliced['toolpath_sha256']==r['gcode'] and
                sliced['preset_sha256']==prefs['process']['profile_sha256'],'stale delivery slice')
        plates[k]=dict(file=r['file'],project_sha256=r['sha256'],toolpath_sha256=r['gcode'],
                       print_settings=r['settings_sha256'],slice_sha256=r['evidence']['slice.json'],
                       part_heights_mm={n:p['layer_mm'] for n,p in r['parts'].items()})
    files=summary['files']
    printed=[n for r in summary['plates'].values() for n in r['parts']]
    require(sorted(printed)==sorted(files),'incomplete delivery plates')
    common=dict(summary_sha256=digest(dest/'summary.json'),source_sha256=summary['source_sha256'],
                assembly_sha256=summary['assembly_sha256'],fit_sha256=summary['fit_sha256'],
                geometry=files,plates=plates,material=prefs['material'],process=prefs['process'],
                nozzle_mm=prefs['nozzle_mm'],density_g_cm3=prefs['density_g_cm3'],
                angles_deg=target['angles_deg'],delivery_status=summary['status'])
    groups=read(dest/'fit.json')['pin_groups']
    require((not groups or ('A' in groups and groups['A'])) and
            set(groups or {'A'})==set(geometry['static']),'incomplete delivery pin groups')
    result={}
    for group,pins in (groups or {'A':{}}).items():
        require(group in ('A','B','C') and group in geometry['static'] and
                pins.keys()==groups.get('A',{}).keys() and
                all(v==(n if group=='A' else n+'__'+group) and v in files for n,v in pins.items()),
                'incomplete or mixed delivery pin group')
        kit='delivery-'+group if groups else 'delivery'
        proof=dict(common,pin_group=group if groups else None,pins=pins)
        for n,load in loads.items():
            require(load['status']=='pending' and load['measured_nmm'] is None and
                    number(load['required_nmm'],'delivery torque')>=0 and n in load['children'] and
                    set(load['children'])<=files.keys(),'invalid delivery load')
            # A substitute in the moving subtree changes mass / lever. Do not lend it A's load.
            if group!='A' and pins.keys() & set(load['children']):continue
            result[kit,n]=dict(scope='delivery',target=load['required_nmm'],protocol=protocol,
                               load=load,process=proof,
                               fingerprint=identity(['delivery-posture/1',kit,n,load,proof,protocol]))
    return result


def contexts(root):
    """Return current identities, including dependent mass and test conditions."""
    result={}
    for folder in sorted((root/'kits').glob('*')):
        if not (folder/'holding_gate.json').exists():continue
        evidence=read(folder/'holding_gate.json')
        for n,r in evidence['joints'].items():
            result[folder.name,n]=dict(fingerprint=identity([evidence['source_sha256'],r['fingerprint'],
                      r['printing'],r['required_nmm'],evidence['process_context'],DEFAULT]),
                      target=r['required_nmm'],protocol=DEFAULT,process=evidence['process_context'])
    if (root/'revision/holding.json').is_file():
        h=read(root/'revision/holding.json')
        for n,r in h['joints'].items():
            for job,proof in h['configurations'].items():
                result['revision-'+job,n]=dict(fingerprint=identity([n,r,proof,h['protocol']]),
                    target=r['required_nmm'],protocol=h['protocol'],process=proof)
        prev=root/'revision/previous-reprint.json'
        if prev.is_file() and read(prev)['compatible']:
            # Different bed layout, same checked parts. Never borrow the new slice hash.
            old={**h['configurations']['reprint'],'project_sha256':read(prev)['previous_sha256'],
                 'toolpath_sha256':None,'previous_layout':True}
            for n,r in h['joints'].items():
                result['revision-previous',n]=dict(fingerprint=identity([n,r,old,h['protocol']]),
                    target=r['required_nmm'],protocol=h['protocol'],process=old)
    delivery=_delivery_contexts(root)
    require(not result.keys() & delivery.keys(),'ambiguous delivery posture identity')
    return result | delivery


def empty_rows(ctx):
    for (kit,n),ev in ctx.items():
        row=dict.fromkeys(FIELDS,'')
        row.update(kit=kit,joint=n,fingerprint=ev['fingerprint'],target_nmm='%.8g'%ev['target'])
        yield row


def csv_text(ctx):
    s=io.StringIO()
    w=csv.DictWriter(s,fieldnames=FIELDS)
    w.writeheader()
    w.writerows(empty_rows(ctx))
    return s.getvalue()


def _check(val):
    return 'pending' if val is None else 'pass' if val else 'fail'


def evaluate_one(row,ctx):
    """Handle partial observations. In particular, 0 nmm is a measurement, not missing."""
    require(row['fingerprint']==ctx['fingerprint'] and row['target_nmm']=='%.8g'%ctx['target'],
            'stale posture identity or target')
    p=ctx['protocol']
    validate_protocol(p)
    def yes(k):
        s=row[k].lower()
        require(s in ('','yes','no','是','否'),f'invalid boolean {k}')
        return None if not s else s in ('yes','是')
    def value(k,lo=0,hi=1e7):
        if not row[k]:return None
        v=float(row[k])
        require(math.isfinite(v) and lo<=v<=hi, f'out of range: {k}')
        return v
    def angle(k):
        return value(k,-360,360)
    def drift(left,right):
        if left is None or right is None:return None
        return abs((left-right+180)%360-180)
    def ok(d):
        return None if d is None else d<=p['drift_limit_deg']
    a=angle('supported_deg')
    b=angle('released_deg')
    c=angle('delayed_deg')
    d=angle('after_cycles_supported_deg')
    e=angle('after_cycles_released_deg')
    f=angle('after_cycles_delayed_deg')
    g=angle('long_deg')
    delay=value('delay_s')
    cycles=value('cycles')
    after=value('after_cycles_delay_s')
    hours=value('long_hours')
    m=value('measured_nmm')
    require(cycles is None or cycles.is_integer(),'cycles must be an integer')
    unblocked=yes('free_of_external_stop')
    old_ok=cycles is not None and cycles>=p['cycles']
    losses=dict(release=drift(a,b),short=drift(a,c),repeat_immediate=drift(d,e),
                repeat_delayed=drift(d,f),long=drift(d,g))
    q=dict(latch=yes('latches'),motion=yes('rotates'),
           release=ok(losses['release']),
           short=ok(losses['short']) if delay is not None and delay>=p['delay_s'] else None,
           wear=None,long=ok(losses['long']) if old_ok and hours is not None and hours>=p['long_hours'] else None,
           torque=None if m is None else m>0 and m>=ctx['target'])
    if old_ok:
        ri=ok(losses['repeat_immediate'])
        rd=ok(losses['repeat_delayed']) if after is not None and after>=p['delay_s'] else None
        q['wear']=False if False in (ri,rd) else True if (ri,rd)==(True,True) else None
    # Full credit needs real provenance and a matching process. Preserve known failures.
    missing=[k for k in ('sample_id','tested_at','material_lot','postprocess')if not row[k]]
    if row['tested_at']:
        t=datetime.fromisoformat(row['tested_at'])
        require(t.utcoffset() is not None and t<=datetime.now(t.tzinfo),'timestamp requires timezone and cannot be future')
    proc=ctx.get('process',{})
    proc=proc.get('process',proc)
    for k in ('material_lot','postprocess'):
        if proc.get(k) and row[k]:require(proc[k]==row[k],f'changed {k}, new evidence required')
    # Treat retrofits as different test pieces. Never use them to validate the dry assembly.
    if row['postprocess'] and not proc.get('postprocess') and row['postprocess'] not in ('none','未处理','仅清支撑','support_only'):
        missing.append('modified_specimen')
    for k,v in q.items():
        if v is True and (missing or (k not in ('latch','motion') and unblocked is not True)):
            q[k]=None
    results={k:_check(q[k]) for k in VERDICTS}
    return dict(joint=row['joint'],kit=row['kit'],sample=row['sample_id'],missing=missing,
                results=results,drift_deg=losses,measured_nmm=m,required_nmm=ctx['target'],
                status='fail' if False in q.values() else 'pending' if None in q.values() else 'pass',
                free_of_external_stop=unblocked,source_row=row)


def evaluate_csv(ctx,text):
    reader=csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    require(reader.fieldnames==FIELDS,'posture sheet columns changed')
    records=[]
    seen=set()
    for entry in reader:
        require(None not in entry and None not in entry.values(),'malformed posture row')
        row={k:v.strip()for k,v in entry.items()}
        key=row['kit'],row['joint']
        require(key in ctx,'stale or unknown assembly')
        ident=(*key,row['sample_id'])
        require(ident not in seen,'duplicate sample id')
        seen.add(ident)
        context=ctx[key]
        rec=evaluate_one(row,context)
        if context.get('scope')=='delivery':
            proof=context['process']
            rec['delivery']=dict(summary_sha256=proof['summary_sha256'],status=proof['delivery_status'],
                                 pin_group=proof['pin_group'],protocol=context['protocol'])
        records.append(rec)
    require(records,'empty posture log')
    missing=[list(k)for k in ctx if not any(t[:2]==k for t in seen)]
    return dict(observations=records,missing_joints=missing,production_ready=False,
                note='Observations only. Missing tests and modified specimens cannot release the original assembly.')


def _delivery_only(ctx):
    return {k:v for k,v in ctx.items() if v.get('scope')=='delivery'}


def _templates(root,ctx):
    for folder,rows in ((root,ctx),(root/'delivery',_delivery_only(ctx))):
        evidence=[dict(kit=k,joint=n,**v) for (k,n),v in rows.items()]
        yield folder/'posture.csv',csv_text(rows).encode('utf-8-sig') if rows else None
        yield folder/'posture-context.json',(
            (json.dumps(evidence,indent=2,ensure_ascii=False,allow_nan=False)+'\n').encode() if rows else None)


def prepare(root):
    require(not (root/'manifest.json').exists(),'sealed package: write observations outside the kit')
    for path,data in _templates(root,contexts(root)):
        if data is not None:path.write_bytes(data)


def verify_templates(root):
    """Reconstruct blank forms even if the package inventory has been rebuilt."""
    if not (root/'task.json').exists() or read(root/'task.json').get('workflow')!='4.6':return
    ctx=contexts(root)
    templates=dict(_templates(root,ctx))
    for folder in (root,root/'delivery'):
        for path in folder.glob('posture*'):
            require(path in templates,f'unexpected posture template: {path.relative_to(root)}')
    for path,data in templates.items():
        valid=not path.exists() if data is None else path.is_file() and path.read_bytes()==data
        require(valid,f'stale or unexpected posture template: {path.relative_to(root)}')
    return ctx


def main():
    from kit_manifest import verify
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--init',action='store_true')
    mode.add_argument('--csv',type=Path)
    parser.add_argument('--delivery',action='store_true',help='only final sliced assemblies, excluding candidates')
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    root=args.root.resolve()
    verify(root)
    ctx=verify_templates(root)
    if (root/'delivery/summary.json').is_file():
        from delivery45 import verify_delivery
        require(verify_delivery(root)==read(root/'release.json').get('delivery'),
                'posture requires the released manufacturing job')
    if ctx is None:ctx=contexts(root)
    if args.delivery:
        ctx=_delivery_only(ctx)
        require(ctx,'no sliced delivery with supported joint loads')
    require(ctx,'no movable joints')
    out=args.out.resolve()
    require(not out.is_relative_to(root) and not out.exists(),'choose a new file outside the sealed kit')
    if args.init:
        data=csv_text(ctx)
    else:
        ev=evaluate_csv(ctx,args.csv.read_text(encoding='utf-8-sig'))
        data=json.dumps(ev,ensure_ascii=False,allow_nan=False,indent=2)+'\n'
    with out.open('x',encoding='utf-8-sig' if args.init else 'utf8') as f:f.write(data)
    print(out)


if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,OSError) as error:sys.exit(str(error))
