"""Morphology routing, goal isolation and final feature evidence for image and mesh runs."""
from __future__ import annotations
from pathlib import Path
import shutil
import tempfile
import numpy as np
import trimesh as tm
from assembly_geometry import require
from slice_check import read,save,digest
from master_spec import read_object
from compare_kits import master_files,intact,candidates
from morphology import survey,policy,experiments

def attach(root,path,task):
    from intake import check,approved_mesh
    # Copy only inputs covered by the review trail. Never follow stray user files.
    state=check(path,ready=True)
    dest=root/'source'
    for f in [state['source'],'intake.json',*(f for e in state['events'] for f in e['files'])]:
        require(not Path(f).is_absolute() and '..' not in Path(f).parts,'unsafe intake path')
        (dest/f).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path/f,dest/f)
    approved=approved_mesh(dest)
    require(digest(approved)==task['source_sha256'],'source changed while copying')
    mode=read(approved.parent/'engine.json')['engine']
    task.update(route='image',original_sha256=state['source_sha256'],intake_sha256=digest(dest/'intake.json'),
        engine=mode,external_reconstruction={'local_mvl':False,'other_local':False,
              'hunyuan_web':True,'other_external':True}.get(mode),inspection_required=True)
    task['stages']['four_view_reconstruction']='reviewed'
    return read(dest/'observed.json')

def measured(root,observed):
    from local_fit import as_solid
    src,_,_=master_files(root)
    mesh=tm.load_mesh(src)
    profile=survey(as_solid(mesh),mesh=mesh)
    route=policy(profile,observed)
    return dict(figure_sha256=digest(src),survey=profile,decision=route)

def plan(root,task,observed,auto):
    if auto or observed:
        evidence=measured(root,observed)
        save(root/'routing.json',evidence)
        route=evidence['decision']
    else:route=None
    if auto:
        task['requested']=['auto']
        task['stance']=route['stance']
        task['goals']=route['goals']
        task['stages'].update(fixed='fixed' in route['goals'],adaptive='motion' in route['goals'])
        if 'motion' not in route['goals']:task['seam_mode']='none'
        elif route['regions']==['neck']:task['seam_mode']='axial'
    return route

def independent(root,task,route,auto):
    """Share only the checked master. A rejected cut does not prevent another design."""
    from split_for_print import run
    from revision_core import joints
    goals=task['goals']
    active=task['stages']
    multi=auto or len(goals)>1
    compact=bool(auto and route['regions']==['neck'])
    status=task.setdefault('goal_status',{})
    def try_goal(goal,fn):
        try:
            fn()
            status[goal]=dict(state='geometry_checked')
        except (ValueError,RuntimeError) as exc:
            if not multi or task.get('revision') or (goal=='motion' and task['seam_mode']=='require'):raise
            status[goal]=dict(state='blocked',reason=str(exc))
            print('[goal]',goal,'blocked:',exc,flush=True)
            if goal=='fixed':active['fixed']=False
            if goal=='motion':
                active['adaptive']=False
                task['seam_mode']='none'
        save(root/'task.json',task)
    if active['uncut']:
        intact(root)
        if 'appearance' in goals:status['appearance']=dict(state='geometry_checked')
    if active['fixed']:
        src,bed,_=master_files(root)
        try_goal('fixed',lambda:run(src,None,root/'kits/F',bed,auto=True,regions=['neck'] if compact else None,
                      stance=task['stance']))
    if active['adaptive']:
        cfg=experiments(route) if compact else task['recipe']
        if compact:task['inferred']=cfg
        try_goal('motion',lambda:candidates(root,['motion'],cfg,task['step_deg'],task['stance'],task['pose'],
                      auto_motion=task['seam_mode'] in ('auto','require'),reuse_intact=True))
        if active['adaptive']:
            names=read(root/'search.json')['completed']
            moving=[k for k in names if joints(read(root/'kits'/k/'assembly.json'))]
            if not moving:status['motion']=dict(state='blocked',reason='no moving link survived screening')
    if auto and 'motion' not in goals:
        for goal in ('fixed','motion'):
            status[goal]=dict(state='review' if route['review'] else 'not_selected',reason=route['reason'])
    save(root/'task.json',task)

def selected(root):
    task=read(root/'task.json')
    if task.get('revision'):
        return 'revision/parts'
    if task['stages']['adaptive'] and task['goal_status']['motion']['state']=='geometry_checked':
        from revision_core import joints
        for k in read(root/'search.json')['completed']:
            folder=root/'kits'/k
            if joints(read(folder/'assembly.json')):return 'kits/'+k
    if task['stages']['fixed'] and task.get('goal_status',{}).get('fixed',{}).get('state')=='geometry_checked':
        return 'kits/F'
    if task['stages']['uncut']:return 'kits/U'
    return None

def final_assets(root,*,audit_to=None):
    """Bind a real post-export master AND a rigidly reassembled candidate, in their rest poses."""
    from revision_core import read_scene
    from feature_contract import validate
    from fidelity import prepare,panels
    from intake import check,files,load_review
    from physical_review import standing_screen
    src,_,_=master_files(root)
    task=read(root/'task.json')
    folder=root/'final' if audit_to is None else audit_to
    folder.mkdir()
    key=selected(root)
    references=None
    d={}
    if task.get('inspection_required'):
        state=check(root/'source',True)
        d=validate(read(root/'source/observed.json'))
        references=root/'source'/state['sheet']/'views'
        checks=prepare(src,folder,d,references,final=True)
        require(not checks['blocking'],'exported figure differs from reference: '+str(checks['blocking']))
    else:
        panels(tm.load_mesh(src),folder/'views3d')
    bind=[src,root/'task.json',root/'routing.json']
    if d:
        save(folder/'inferred.json',dict(origin=d.get('source_view','single view'),declared_form=d['form'],
            inferred_count=d.get('inferred_count'),unknown_surfaces='All unseen surfaces, back relief and hidden roots are inferred.',
            dimensions='Nominal process defaults unless specified. Feature observations do not set geometry.',
            feature_order=[f['name'] for f in d['features']]))
    report=dict(design=key or 'master',moving=False,source_sha256=digest(src),physical_fit='pending')
    report['support_polygon']=read(root/'routing.json')['survey']['support_polygon']
    if key:
        if (root/'delivery/summary.json').exists():
            kit=root/'delivery/parts'
            report['delivery']=digest(root/'delivery/summary.json')
            bind.extend([root/'delivery/summary.json',root/'delivery/geometry.json',root/'delivery/fit.json'])
        else:kit=root/key
        a=read(kit/'assembly.json')
        require(a['source_sha256']==digest(src),'assembly from another master')
        bind.extend([kit/'assembly.json',*(kit/(k+'.stl') for k in a['parts'])])
        scene=read_scene(kit,a)
        model=tm.util.concatenate(list(scene.values()))
        from fidelity import compare_rest
        report['rest_projection']=compare_rest(tm.load_mesh(src),model)
        panels(model,folder/'assembled',d.get('form','other'))
        pose_file=(root/'revision/pose.json' if key=='revision/parts' else kit/'motion_report.json')
        if pose_file.exists():
            bind.append(pose_file)
            pose=read(pose_file)
            if 'pose' in pose:pose=pose['pose']
            transforms=pose['transforms']
            report.update(moving=True,angles_deg=pose['angles_deg'])
            posed=tm.util.concatenate([m.copy().apply_transform(transforms[k]) for k,m in scene.items()])
            panels(posed,folder/'posed',d.get('form','other'))
        else:transforms={k:np.eye(4) for k in scene}
        originals={n:tm.load_mesh(kit/(n+'.stl')) for n in a['parts']}
        report['standing']=standing_screen(originals,a['parts'],transforms,task['stance'])
    save(folder/'assembly-review.json',report)
    if audit_to is not None:return
    if d:
        bind.extend([root/'source/intake.json',root/'source/observed.json'])
        names=files(root,[f.relative_to(root).as_posix() for f in [*bind,*folder.rglob('*')] if f.is_file()])
        save(folder/'check.json',load_review(root,d,'final',names))

def validated(root,*,deep=False,observation=None):
    from intake import check,approved_mesh,load_review,files
    from feature_contract import check_review,validate
    task=read_object(root/'task.json')
    d=None
    src,_,_=master_files(root)
    require(digest(root/'inputs'/task['input'])==task['source_sha256'],'mesh snapshot mismatch')
    folder=root/'final'
    if task.get('inspection_required'):
        original=root/'source'
        require(task.get('route')=='image' and (root/'routing.json').is_file(),'image route missing')
        state=check(original,True)
        require(task['original_sha256']==state['source_sha256'] and digest(original/'intake.json')==task['intake_sha256']
                and digest(approved_mesh(original))==task['source_sha256'],'input lineage changed')
        d=validate(read_object(original/'observed.json'))
        key=read_object(folder/'check.json')
        names=key['files']
        require(set(['task.json','routing.json','source/intake.json','source/observed.json','final/assembly-review.json',
               'final/fidelity.json','final/views3d/orthographic.png',src.relative_to(root).as_posix()])<=set(names),
                'missing final evidence')
        require(names==files(root,names) and key==load_review(root,d,'final',names),'stale final inspection')
        from fidelity import ANGLES
        subfolders=['views3d']+(['assembled'] if selected(root) else [])
        if read(folder/'assembly-review.json')['moving']:subfolders+=['posed']
        require(all(f'final/{sub}/{k}.png' in names for sub in subfolders for k in [*ANGLES,'orthographic']),
                'final views incomplete')
        evidence=read_object(folder/'fidelity.json')
        require(not evidence['blocking'] and evidence['volume'] and evidence['components']==1
                and evidence['sha256']==digest(src),'final mesh unverified')
        obs=read_object(observation or folder/'result.json')
        problems=check_review(d,obs,'final',key['evidence_sha256'])
        require(not problems,'final review blocked: '+str(problems))
    if (root/'routing.json').is_file():
        info=read_object(root/'routing.json')
        require(info['figure_sha256']==digest(src) and info['decision']==policy(info['survey'],d),'route changed')
        if deep:
            require(info==measured(root,d),'section survey does not reproduce')
            # Reassemble from individual STL files in a separate directory. Do not
            # trust a cached image or its filename as proof of what was measured.
            with tempfile.TemporaryDirectory(prefix='ctp44-audit-') as scratch:
                replay=Path(scratch)/'final'
                final_assets(root,audit_to=replay)
                require({p.relative_to(replay) for p in replay.rglob('*') if p.is_file()}==
                        {p.relative_to(folder) for p in folder.rglob('*') if p.is_file()
                         and p not in (folder/'result.json',folder/'check.json')},'incomplete final panels')
                for p in replay.rglob('*'):
                    if not p.is_file():continue
                    saved=folder/p.relative_to(replay)
                    if p.suffix=='.json':
                        require(read(p)==read(saved),'recomputed measurements differ: '+saved.name)
                    else:
                        from PIL import Image
                        with Image.open(p) as a, Image.open(saved) as b:
                            require(a.size==b.size and a.mode==b.mode and a.tobytes()==b.tobytes(),
                                    'reassembled projection differs: '+saved.name)
        if task.get('requested')==['auto']:
            decision=info['decision']
            if task.get('workflow')=='4.6' and decision['review']:
                require(all(task['goal_status'].get(k)==dict(state='review',reason=decision['reason'])
                            for k in ('fixed','motion')), 'unconfirmed anatomy must retain its review')
            require(task['goals']==decision['goals'] and task['stance']==decision['stance'] and
                    task['input_names']==[task['input']] and task.get('inferred')==experiments(decision)
                    and not any(task.get(k) for k in ('pose','recipe','prior_sha256','historical_views_sha256')),
                    'unrequested manual settings')
        proof=read(folder/'assembly-review.json')
        require(proof['design']==(selected(root) or 'master') and proof['source_sha256']==digest(src),
                'selected assembly changed')
        if task.get('goal_status',{}).get('motion',{}).get('state')=='geometry_checked':
            require(proof['moving'],'no verified moving design')
    if observation is not None:
        require(task.get('inspection_required'),'no image review expected')
        save(folder/'result.json',obs)
    return dict(image_review='accepted' if d else 'not_applicable',
              route=task.get('route'),design=selected(root),goals=task.get('goal_status',{}))
