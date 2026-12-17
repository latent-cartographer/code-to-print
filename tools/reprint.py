"""Post-run join with an actual prior job. The blind search never receives a prior model."""
from __future__ import annotations
import argparse
from pathlib import Path
import tempfile
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import numpy as np
from assembly_geometry import require
from revision_core import read,save,digest,identity
from delivery45 import (ap, master_files, work_settings, verify_delivery, selection, cohort,
                        readback, export, verify_plates)
import kit_manifest
from workflow import stage_workspace


def compare(n,m,r,target):
    # Reject changed print orientation, scale or shape. Ignore XY placement only.
    v=r['mesh']
    bounds=float(abs(v.bounds-m.bounds).max())
    vol=float(abs(v.volume-m.volume))
    a=r['options']; b=target['options']
    # Support painting can change over time. Only the physical settings on retained
    # parts are compared here. Reprinting a formerly blocked bore is still possible.
    settings=a==b
    distance=None
    if settings and bounds<.005 and vol<max(.01,m.volume*2e-5):
        distance=ap.deviation(v,m)
    return dict(compatible=bool(distance is not None and distance<.005),same_options=settings,
                distance_mm=distance,volume_difference_mm3=vol,max_bound_shift_mm=bounds)


def diff(d,summary,old,settings,rig):
    prior,prev,_=ap.load_plate(old)
    require(settings==prev,'original and current process differ, check prior job')
    target={}
    for r in summary['plates'].values():
        batch=ap.load_plate(d/r['file'])[0]
        require(not batch.keys()&target.keys(),'duplicate replacement object')
        target.update(batch)
    new={n:r['mesh'] for n,r in target.items()}
    require(set(rig['parts'])<=new.keys(),'missing primary parts')
    require(set(prior)&rig['parts'].keys(),'no comparable component')
    decisions={n:compare(n,m,prior[n],target[n]) for n,m in new.items() if n in prior}
    reuse={n for n,r in decisions.items() if r['compatible']}
    # Both members of an altered ball envelope travel together. Keep all sizes of a pin set together.
    groups=[]
    for c in rig['cuts']:
        if any('seam' in j for j in c['joints']):groups.append({c['parent'],c['child']})
    pins={j['pin'] for c in rig['cuts'] for j in c['joints'] if 'pin' in j}
    if pins:groups.append({n for n in target if n.split('__',1)[0] in pins})
    before=None
    while before!=reuse:
        before=set(reuse)
        for group in groups:
            if group-reuse:reuse-=group
    require(reuse&rig['parts'].keys(),'no matching primary part, use the complete release')
    ship={n:m for n,m in new.items() if n not in reuse}
    retained={n:prior[n]['mesh'] for n in reuse}
    require(ship,'no geometric replacements are required')
    return ship,retained,dict(project=digest(old),settings_sha256=identity(settings),compare=decisions,
        reprint=sorted(ship),reuse=sorted(reuse),cohorts=[sorted(x) for x in groups],
        physical_verified=False)


def run(args):
    root=args.root.resolve()
    dest=args.out_dir.resolve()
    old=args.prior_project.resolve()
    kit_manifest.verify(root)
    release=read(root/'release.json')
    delivery=verify_delivery(root)
    require(release.get('delivery')==delivery and delivery['status']=='digitally_checked',
            'expected a checked 4.5 manufacturing package')
    d=root/'delivery'
    summary=read(d/'summary.json')
    _,rig,_,pose=selection(root)
    fit=read(d/'fit.json')
    _,_,prefs=master_files(root)
    settings,_=work_settings(root)
    send,reuse,lineage=diff(d,summary,old,settings,rig)
    layers=summary['layer_overrides']
    require(not dest.is_relative_to(root),'store the new package outside the sealed input')
    if args.verify:
        kit_manifest.verify(dest)
        recorded=read(dest/'repair.json')
        require(recorded['prior']==lineage and recorded['new']==delivery['sha256'],'stale source')
        plates=recorded['plates']
        verify_plates(root,dest,plates,send,rig,fit,layers,prefs,True)
        require(cohort(root,rig,readback(dest,plates)|reuse,fit,pose,prefs)==read(dest/'mounted.json'),
                'assembled replacement no longer matches')
        print('verified',dest)
        return
    require(not dest.exists() and args.studio and args.studio.is_file(),'need new output directory and --studio')
    dest.parent.mkdir(exist_ok=True,parents=True)
    with stage_workspace(dest,False) as batch,tempfile.TemporaryDirectory() as tmp:
        plates=export(root,batch,Path(tmp),args.studio.resolve(),send,rig,fit,layers,prefs,role='reprint')
        require(all(not p['flags'] and p['paths']!='review' for p in plates.values()),
                'local slice inspection found a problem')
        verify_plates(root,batch,plates,send,rig,fit,layers,prefs,False)
        actual=readback(batch,plates)|reuse
        result=cohort(root,rig,actual,fit,pose,prefs)
        require(not result.get('review'),'manual assembly review needed')
        save(batch/'mounted.json',result)
        save(batch/'repair.json',dict(prior=lineage,new=delivery['sha256'],plates=plates,physical_verified=False))
        kit_manifest.build(batch)
        kit_manifest.verify(batch)
        require(not dest.exists(),'destination in use')
        batch.rename(dest)
    print('reuse',sorted(reuse),'reprint',sorted(send))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path)
    p.add_argument('--prior-project',type=Path,required=True)
    p.add_argument('--studio',type=Path)
    p.add_argument('--out-dir',type=Path,required=True)
    p.add_argument('--verify',action='store_true')
    try:run(p.parse_args())
    except (ValueError,RuntimeError,OSError) as err:p.error(str(err))
