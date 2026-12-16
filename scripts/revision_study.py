"""Search from the master, replay the real baseline and retain only compatible cuts."""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile

import numpy as np
import trimesh as tm

from a1_project import check_prior
from assembly_geometry import frame,require
from compare_kits import master_files
from revision_core import (digest, identity, joints, local_shas, read, read_scene, save, transforms,
                           validate_spec)
from revision_geometry import make_scene,propose
from revision_motion import (Screen,entry_paths,pose_evidence,pose_grid,test_grid)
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
    old=make_scene(kit,src,cfg,{},baseline)
    originals=read_scene(baseline,old)
    check=check_prior(prior,baseline,old,cfg) if prior else None
    if check:save(result/'prior.json',check)
    screen=Screen(originals,old)
    neutral=screen.neutral()
    old_pose=pose_evidence(screen,target,task['step_deg'],prefs)
    old_visual,pics=evaluate(raw,triangles(originals),old,cfg,preview=True)
    commands,groups=pose_grid(old,cfg)
    print('[revision] joint-local screening, including all baseline BVH hits',flush=True)
    blocked,grid=test_grid(screen,commands,groups)
    report={'flat':dict(visible=old_visual,grid=grid,neutral=neutral,pose=old_pose,
                         status='reference',violations=_limits(old_visual,old_visual),scene=transforms(old))}
    np.savez_compressed(result/'pose-grid.npz',baseline_blocked=blocked,**commands)
    del screen
    items,skips=propose(master,old,cfg)
    eligible={}
    for key,profile in items.items():
        if not profile:continue
        print(f'[revision] testing {key}',flush=True)
        folder=work/key
        ev=report[key]=dict(profile=profile,status='rejected')
        try:
            data=make_scene(kit,src,cfg,profile,folder)
            new=read_scene(folder,data)
            vis,_=evaluate(raw,triangles(new),old,cfg)
            ev.update(visible=vis,violations=_limits(vis,old_visual),scene=transforms(data))
            require(not ev['violations'],', '.join(ev['violations']))
            screen=Screen(new,data)
            ev['neutral']=screen.neutral()
            pose=pose_evidence(screen,target,task['step_deg'],prefs)
            ev.update(pose=pose,landmarks=_anchors(originals,old,data,old_pose,pose))
            ev['entry']=entry_paths(screen)
            ev['reuse']=lineage(old,data,baseline,folder,ev['entry'])
            lost,ev['grid']=test_grid(screen,commands,groups,blocked)
            require(ev['grid']['lost']==0, f"{ev['grid']['lost']} previously valid poses lost")
            # Rank only fully checked candidates. Minimise worst local loss, then mean and cost.
            loss=[v['percent']['retreated']+v['percent']['added'] for v in vis['regions'].values()]
            criteria=[max(loss),float(np.mean(loss)),len(ev['reuse']['reprint']),
                      sum(m['shift_mm']for m in ev['landmarks'].values())]
            ev.update(status='eligible',ranking=criteria)
            eligible[key]=criteria
        except (ValueError,RuntimeError) as exc:
            ev['reason']=str(exc)
        print('[revision]',key,ev['status'],ev.get('reason',''),flush=True)
        save(result/'candidates.json',report)
    require(eligible,f'no compliant seam candidates: {[(k,v.get("reason"))for k,v in report.items()]}')
    winner=min(eligible,key=eligible.get)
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
    final,images=evaluate(raw,triangles(scene),old,cfg,preview=True)
    require(final==selected['visible'],'surface result not reproducible')
    chart(result/'seams.png',cfg['ball_joints'],pics,images,old_visual,final)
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
         on_prior_project=check is not None,grid_sha256=digest(result/'pose-grid.npz'),
         highest_priority='Retain every acceptable reference pose and the requested path before ranking visible loss.'))
    return result
