"""Post-run join with an actual prior job. The blind search never receives a prior model."""
from __future__ import annotations
import argparse
from pathlib import Path
import tempfile
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from compat46 import native_rows,pin_scope,source_gate,mounted_gate
from standing46 import delivered_standing,standing_issues
from motion46 import verify_motion_evidence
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
    settings=a==b and r.get('process46')==target.get('process46')
    distance=None
    if settings and bounds<.005 and vol<max(.01,m.volume*2e-5):
        distance=ap.deviation(v,m)
    return dict(compatible=bool(distance is not None and distance<.005),same_options=settings,
                distance_mm=distance,volume_difference_mm3=vol,max_bound_shift_mm=bounds)


def diff(d,summary,old,settings,rig,*,legacy=False,expected_sha256=None):
    project=digest(old)
    if expected_sha256 is not None:
        require(project==expected_sha256.lower(),'wrong previous project SHA-256')
    bed=rig.get('build_volume_mm',[256]*3)
    prior,application=native_rows(old,settings,bed)
    require(project==digest(old),'prior job changed during comparison')
    target={}
    for r in summary['plates'].values():
        path=d/r['file']
        require(digest(path)==r['sha256'],'changed replacement project')
        batch,_=native_rows(path,settings,bed)
        require(batch.keys()==r['parts'].keys(),'replacement inventory changed')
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
    require(ship,'no replacements are required')
    lineage=dict(project=project,settings_sha256=identity(settings),compare=decisions,
        reprint=sorted(ship),reuse=sorted(reuse),cohorts=[sorted(x) for x in groups],
        physical_verified=False)
    if not legacy:
        def reason(n):
            if n in reuse:return 'reuse'
            if n not in prior:return 'absent_from_prior'
            if not decisions[n]['same_options']:return 'different_process'
            if not decisions[n]['compatible']:return 'different_geometry'
            return 'paired_replacement'
        lineage.update(application=application,omitted_prior=sorted(prior.keys()-target.keys()),
                       decisions={n:reason(n) for n in sorted(target)})
    return ship,retained,lineage


def screen_source(d,delivery,summary,rig,pose,task,*,legacy,with_base):
    require(task.get('workflow') in ('4.5','4.6'),'unsupported repair source workflow')
    current_source=task['workflow']=='4.6'
    require(not (legacy and current_source),'cannot downgrade a 4.6 repair')
    geometry=read(d/'geometry.json')
    if not (current_source or legacy):
        # New repairs of an older release must pass today's standing gate. The
        # source package remains sealed and the old verdict is never overwritten.
        source_gate(delivery,geometry,v46=False,with_base=False)
        standing=delivered_standing(rig,readback(d,summary['plates']),pose,task['stance'])
        geometry=dict(geometry,standing=standing)
        issues=standing_issues(standing)
        if issues:delivery=dict(delivery,status='review',review=issues)
    warnings=source_gate(delivery,geometry,v46=not legacy,with_base=with_base)
    return geometry,warnings


def run(args):
    root=args.root.resolve()
    dest=args.out_dir.resolve()
    old=args.prior_project.resolve()
    kit_manifest.verify(root)
    release=read(root/'release.json')
    delivery=verify_delivery(root)
    require(release.get('delivery')==delivery,'inconsistent source release')
    require(not dest.is_relative_to(root),'store the new package outside the sealed input')
    d=root/'delivery'
    task=read(root/'task.json')
    with_base=getattr(args,'with_base',False)
    legacy=False
    if args.verify:
        kit_manifest.verify(dest)
        recorded=read(dest/'repair.json')
        legacy=task.get('workflow')=='4.5' and 'schema' not in recorded
        require(recorded.get('physical_verified') is False,'unexpected physical verification claim')
        if not legacy:
            require(recorded.get('schema')==2 and type(recorded.get('with_base')) is bool,
                    'invalid repair record')
            require(not with_base or recorded['with_base'],'base was not specified for this repair')
            with_base=recorded['with_base']
    summary=read(d/'summary.json')
    _,rig,_,pose=selection(root)
    geometry,warnings=screen_source(d,delivery,summary,rig,pose,task,legacy=legacy,with_base=with_base)
    fit=read(d/'fit.json')
    _,_,prefs=master_files(root)
    settings,_=work_settings(root)
    send,reuse,lineage=diff(d,summary,old,settings,rig,legacy=legacy,expected_sha256=getattr(args,'prior_sha256',None))
    layers=summary['layer_overrides']
    pins=pin_scope(rig,fit,send.keys()|reuse.keys())

    def inspect(folder,plates,deep):
        verify_plates(root,folder,plates,send,rig,fit,layers,prefs,deep)
        actual=readback(folder,plates)|reuse
        require(actual.keys()==summary['files'].keys(),'mixed assembly differs from delivery inventory')
        result=cohort(root,rig,actual,fit,pose,prefs,v46=not legacy)
        mixed=mounted_gate(result,plates,v46=not legacy,with_base=with_base,source_warnings=warnings)
        record=dict(prior=lineage,new=delivery['sha256'],plates=plates,physical_verified=False)
        if not legacy:
            verify_motion_evidence(result,rig,pose)
            if pins['groups']:
                require(set(result['static'])==set(pins['groups']),'missing mixed static pin check')
            notes=['delivery: '+x for x in warnings]+['mixed: '+x for x in mixed]
            scope=dict(pins,entry_group=pins['main_group'] if result.get('entry') else None,
                       trajectory_group=pins['main_group'] if result.get('motion') else None)
            record.update(schema=2,pin_checks=scope,with_base=with_base,source_standing=geometry['standing'],
                          status='review' if notes else 'digitally_checked',review=notes)
            if notes:print('review (base required)',*notes,flush=True)
        return result,record

    if args.verify:
        require(recorded['prior']==lineage and recorded['new']==delivery['sha256'],'stale source')
        result,expected=inspect(dest,recorded['plates'],True)
        require(identity(result)==identity(read(dest/'mounted.json')),'assembled replacement no longer matches')
        require(identity(recorded)==identity(expected),'modified repair verdict')
        print('verified',dest)
        return
    require(not dest.exists() and args.studio and args.studio.is_file(),'need new output directory and --studio')
    dest.parent.mkdir(exist_ok=True,parents=True)
    with stage_workspace(dest,False) as batch,tempfile.TemporaryDirectory() as tmp:
        plates=export(root,batch,Path(tmp),args.studio.resolve(),send,rig,fit,layers,prefs,role='reprint')
        result,record=inspect(batch,plates,False)
        save(batch/'mounted.json',result)
        save(batch/'repair.json',record)
        kit_manifest.build(batch)
        kit_manifest.verify(batch)
        require(not dest.exists(),'destination in use')
        batch.rename(dest)
    print('reuse',sorted(reuse),'reprint',sorted(send))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path)
    p.add_argument('--prior-project',type=Path,required=True)
    p.add_argument('--prior-sha256',help='Expected SHA-256 of the actual previous 3MF')
    p.add_argument('--with-base',action='store_true',
                   help='Use the matching checked base for a standing-only 4.6 review. Retains warnings.')
    p.add_argument('--studio',type=Path)
    p.add_argument('--out-dir',type=Path,required=True)
    p.add_argument('--verify',action='store_true')
    try:run(p.parse_args())
    except (ValueError,KeyError,RuntimeError,OSError) as err:p.error(str(err))
