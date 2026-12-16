"""Search from the master, replay the real baseline and retain only compatible cuts."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import shutil
import tempfile

import numpy as np
import trimesh as tm

from a1_project import check_prior
from automatic_seams import reference_profile
from assembly_geometry import frame,require
from compare_kits import master_files
from revision_core import (digest, identity, joints, local_shas, read, read_scene, save, transforms,
                           validate_spec)
from revision_geometry import make_scene,propose,JointBuildFailure
from revision_motion import Screen,entry_paths,pose_evidence,BlockedPath
from pose_challenge import suites,verify_recovered
from clearance_relief import measure,witnesses
from seam_repair import Retry,local_frontier,profile_token
from visible_surface import evaluate,triangles,chart


def lineage(old,new,oldfolder,newfolder,paths):
    """Compute the minimum delta at part level and validate every mixed interface."""
    before=local_shas(oldfolder,old)
    after=local_shas(newfolder,new)
    require(before.keys()==after.keys(),'non-comparable assembly inventory')
    changed=[n for n in after if before[n]!=after[n] or
             not np.allclose(old['parts'][n]['model_to_stl'],new['parts'][n]['model_to_stl'],atol=1e-6,rtol=0)]
    same=[n for n in after if n not in changed]
    interfaces=[]
    record={c['child']:c for c in old['cuts']}
    for c in new['cuts']:
        n=c['child']
        original=record[n]
        owners={c['parent'],n}|{j['pin']for j in c['joints']if 'pin'in j}
        require(c['parent']==original['parent'] and len(c['joints'])==len(original['joints']),'incompatible assembly graph')
        if not owners.intersection(same) or not owners.intersection(changed):continue
        require(np.allclose(frame(c),frame(original),atol=1e-7,rtol=0) and
                np.allclose(c['origin_mm'],original['origin_mm'],atol=1e-5,rtol=0),f'mated axis changed at {n}')
        dimensions=[]
        for a,b in zip(c['joints'],original['joints']):
            keys=[k for k in a.keys()|b.keys() if k.endswith('_mm') or k in ('pin','type','contact_profile')]
            row={k:a.get(k) for k in sorted(keys)}
            require(row=={k:b.get(k) for k in sorted(keys)},f'interface mismatch at {n}')
            dimensions.append(row)
        require(n in paths,'missing assembly travel check')
        interfaces.append(dict(child=n,parent=c['parent'],retained=sorted(owners.intersection(same)),
                               dimensions=dimensions,axis=c['normal'],path_samples=paths[n]['samples']))
    return dict(reprint=changed,reuse=same,before=before,after=after,interfaces=interfaces,
                criterion='Identical STL and assembly transform. Mixed interfaces retain centre, frame, dimensions and sampled path.')


def _limits(metrics,reference):
    fail=[]
    for n,item in metrics['regions'].items():
        if not item['passed']:fail.append(f'{n} exceeds visible deviation limit')
        if item['percent']['retreated']>reference['regions'][n]['percent']['retreated']+.005:
            fail.append(f'{n} regressed against the prior assembly')
    return fail


def _anchors(old_scene,old_data,new_data,old_pose,pose):
    """Use the very same point on each link, not the two meshes' different farthest points."""
    out={}
    for n,c in joints(new_data).items():
        old=joints(old_data)[n]
        a=np.array(old['joints'][0]['center_mm'])
        b=np.array(c['joints'][0]['center_mm'])
        verts=old_scene[n].vertices
        mark=verts[np.linalg.norm(verts-a,axis=1).argmax()]
        ends=[(np.array(t['transforms'][n])@np.r_[mark,1])[:3]for t in (old_pose,pose)]
        out[n]=dict(previous_center=a.tolist(),center=b.tolist(),shift_mm=float(np.linalg.norm(b-a)),
                    same_point_mm=mark.tolist(),old_end_mm=ends[0].tolist(),end_mm=ends[1].tolist(),
                    end_shift_mm=float(np.linalg.norm(ends[0]-ends[1])))
    return out


class NoCandidate(ValueError):
    """Attempted a bounded revision; retain the evidence without publishing its meshes."""


def study(root,cfg,prior,work):
    validate_spec(cfg)
    src,bed,prefs=master_files(root)
    task=read(root/'task.json')
    if 'source_sha256'in cfg:require(task['source_sha256']==cfg['source_sha256'],'wrong GLB for revision')
    kit=root/'kits'/cfg['design']
    require((kit/'motion_report.json').is_file(),'revision requires a successful motion reference kit')
    plan=read(kit/'plan.json')
    target=read(kit/'pose.json')
    prefs.update(min_hold_ratio=plan['min_hold_ratio'])
    master=tm.load_mesh(src)
    raw=master.triangles.astype('f')
    result=root/'revision'
    result.mkdir()
    save(result/'profile.json',cfg)
    baseline=work/'flat'
    print('[revision] rebuilding baseline from the uncut master',flush=True)
    old=make_scene(kit,src,reference_profile(task,cfg),{},baseline)
    originals=read_scene(baseline,old)
    check=check_prior(prior,baseline,old,cfg) if prior else None
    if check:save(result/'prior.json',check)
    screen=Screen(originals,old)
    neutral=screen.neutral()
    old_pose=pose_evidence(screen,target,task['step_deg'],prefs)
    old_visual,pics=evaluate(raw,triangles(originals),old,cfg,preview=True)
    tests=suites(result,old,cfg)
    print('[revision] baseline motion and off-grid challenge',flush=True)
    reference=dict(visible=old_visual,neutral=neutral,pose=old_pose,status='reference',
                   violations=_limits(old_visual,old_visual),scene=transforms(old))
    for test in tests:
        _,reference[test.key]=test.measure(screen)
    report={'flat':reference}
    del screen
    items,skips=propose(master,old,cfg)
    eligible={}
    masks={}
    sweep_cache={}
    refs={}

    def attempt(key,profile,trace=None):
        folder=work/key
        ev=report[key]=dict(profile=profile,status='rejected')
        if trace:ev['repair']=trace
        print('[revision] testing',key,trace or '',flush=True)
        try:
            data=make_scene(kit,src,cfg,profile,folder,sweep_cache=sweep_cache)
            new=read_scene(folder,data)
            vis,_=evaluate(raw,triangles(new),old,cfg)
            ev.update(visible=vis,violations=_limits(vis,old_visual),scene=transforms(data))
            require(not ev['violations'],', '.join(ev['violations']))
            finishing=bool(trace and trace['method']=='clearance')
            if finishing:
                ev['relief']=data['clearance_relief']
                ev['margin']=measure(new,data,cfg,refs)
                require(not ev['margin']['tight'],'insufficient exterior movement clearance')
            engine=Screen(new,data)
            ev['neutral']=engine.neutral()
            pose=pose_evidence(engine,target,task['step_deg'],prefs)
            ev.update(pose=pose,landmarks=_anchors(originals,old,data,old_pose,pose))
            ev['entry']=entry_paths(engine)
            ev['reuse']=lineage(old,data,baseline,folder,ev['entry'])
            checked={}
            for test in tests:
                bad,evidence=test.measure(engine)
                ev[test.key]=evidence
                checked[test.key]=bad
                if evidence['lost']:
                    raise ValueError(f"{test.key}: {evidence['lost']} previously valid poses lost")
            loss=[v['percent']['retreated']+v['percent']['added'] for v in vis['regions'].values()]
            criteria=[0 if finishing else 1,max(loss),float(np.mean(loss)),len(ev['reuse']['reprint']),
                      sum(m['shift_mm']for m in ev['landmarks'].values())]
            ev.update(status='eligible',ranking=criteria)
            eligible[key]=criteria
            masks[key]=checked
        except (ValueError,RuntimeError) as exc:
            if isinstance(exc, JointBuildFailure):ev['failed_cut']=exc.child
            if isinstance(exc, BlockedPath):
                ev['path_intersections']=[m for row in exc.marks.values() for m in row]
            ev['reason']=str(exc)
            if folder.exists():shutil.rmtree(folder)
        print('[revision]',key,ev['status'],ev.get('reason',''),flush=True)
        save(result/'candidates.json',report)

    for key,profile in items.items():
        if profile:attempt(key,profile)
    retry=Retry(master,old,cfg,items)
    proposals=local_frontier(report,old)
    if proposals and profile_token(proposals[0]) not in retry.seen:
        retry.seen.add(profile_token(proposals[0]))
        attempt('combined',*proposals)
    attempts=0
    while not eligible and attempts<retry.limit:
        nxt=retry.next(report)
        if not nxt:break
        attempts+=1
        attempt(f'repair{attempts:02d}',*nxt)
    if not eligible:
        save(result/'candidates.json',report)
        raise NoCandidate(f'no compliant seam candidates after {len(report)-1} trials: '
                          f'{[(k,v.get("reason")) for k,v in report.items() if k!="flat"][:5]}')
    provisional=min(eligible,key=eligible.get)
    refs=witnesses(report,old)
    candidate=read(work/provisional/'assembly.json')
    margin=measure(read_scene(work/provisional,candidate),candidate,cfg,refs)
    report[provisional]['margin']=margin
    tight=margin['tight']
    if tight and task.get('seam_mode') in ('auto','require'):
        # Change just one side of each challenged joint. Select from complete
        # assemblies, never from a render or a local distance approximation.
        for side in ('child','parent'):
            profile=deepcopy(report[provisional]['profile'])
            if not set(tight)<=set(profile):break
            for n in tight:profile[n]['clearance_side']=side
            attempt('clear_'+side,profile,dict(parent=provisional,method='clearance',side=side,links=tight))
        sweep_cache.clear()
    winner=min(eligible,key=eligible.get)
    selected_margin=report[winner]['margin']
    save(result/'clearance.json',dict(provisional=provisional,initial=margin,selected=winner,
         final=selected_margin,relief=report[winner].get('relief',{}),
         status=('unresolved' if selected_margin['tight'] else 'measured') if refs else 'no_matching_contacts'))
    if selected_margin['tight'] and task.get('seam_mode') in ('auto','require'):
        save(result/'candidates.json',report)
        raise NoCandidate('insufficient external clearance on recovered poses: '+', '.join(selected_margin['tight']))
    archive={test.key:test.record(masks[winner][test.key]) for test in tests}
    selected=report[winner]
    selected['status']='selected'
    print('[revision] selected',winner,flush=True)
    shutil.copytree(work/winner,result/'parts')
    data=read(result/'parts/assembly.json')
    for c in data['cuts']:
        if c['joints'][0]['type']=='ball':
            c['insertion']=c['joints'][0]['insertion']=selected['entry'][c['child']]
    save(result/'parts/assembly.json',data)
    scene=read_scene(result/'parts',data)
    recovered=verify_recovered(Screen(scene,data),tests,report,winner)
    save(result/'recovered.json',recovered)
    final,images=evaluate(raw,triangles(scene),old,cfg,preview=True)
    require(final==selected['visible'],'surface result not reproducible')
    chart(result/'seams.png',cfg['ball_joints'],pics,images,old_visual,final)
    from seam_preview import chart as appearance_chart
    appearance_chart(result,originals,scene,old,reference,selected)
    sensitivity=[]
    for name,shape in [('reference',originals),('revised',scene)]:
        check2,_=evaluate(raw,triangles(shape),old,cfg,pitch=cfg['pitch_mm']*2)
        sensitivity.append(dict(model=name,metrics=check2))
    save(result/'resolution-check.json',sensitivity)
    save(result/'candidates.json',report)
    save(result/'changes.json',selected['reuse'])
    save(result/'pose.json',selected['pose'])
    save(result/'search.json',dict(winner=winner,excluded_search_regions=skips,
         limits=dict(external_gap_mm=cfg['external_gap_mm'],threshold_mm=cfg['depth_mm'],
                     views_deg=cfg['views_deg'],max_loss_pct=cfg['max_loss_pct'],max_add_pct=cfg['max_add_pct']),
         on_prior_project=check is not None,grid_sha256=archive['grid'],challenge_sha256=archive['challenge'],
         recovered_sha256=digest(result/'recovered.json'),clearance_sha256=digest(result/'clearance.json'),
         repair_count=attempts,repair_limit=retry.limit,
         highest_priority='Retain every acceptable reference pose and requested path. In automatic mode, check movement clearance on counterexamples before ranking visible loss.'))
    return result
