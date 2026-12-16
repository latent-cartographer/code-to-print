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
from revision_core import identity,read,save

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
    return result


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
        records.append(evaluate_one(row,ctx[key]))
    require(records,'empty posture log')
    missing=[list(k)for k in ctx if not any(t[:2]==k for t in seen)]
    return dict(observations=records,missing_joints=missing,production_ready=False,
                note='Observations only. Missing tests and modified specimens cannot release the original assembly.')


def prepare(root):
    ctx=contexts(root)
    if ctx:
        (root/'posture.csv').write_text(csv_text(ctx),encoding='utf-8-sig')
        save(root/'posture-context.json',[dict(kit=k,joint=n,**v)for (k,n),v in ctx.items()])


def main():
    from kit_manifest import verify
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--init',action='store_true')
    mode.add_argument('--csv',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    root=args.root.resolve()
    verify(root)
    ctx=contexts(root)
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
