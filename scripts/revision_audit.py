"""Cross-check the release using the actual files, not summary flags alone."""
from __future__ import annotations

import numpy as np
from pathlib import Path

from automatic_seams import reference_profile
from assembly_geometry import require
from compare_kits import master_files
from revision_core import (digest,identity,joints,local_shas,read,save,transforms,validate_spec)
from revision_video import binding,frame_signatures,PRODUCT_CUTS
from camera_plan import CUTS,CAMERA_CUTS,VISIBLE,LAPSES


def audit_film(d,deep=False):
    folder=d/'film'
    proof=read(folder/'sources.json')
    report=read(folder/'qa.json')
    require(report['sources_sha256']==digest(folder/'sources.json') and proof['binding']==binding(d),
            'film belongs to another revision')
    stages=read(d/'plates.json')
    require(set(proof['jobs'])==set(stages)&{'full','reprint'},'missing movie')
    require(set(report['media'])==set(proof['jobs'])|{'showcase'},'film inventory incomplete')
    for key,job in proof['jobs'].items():
        s=stages[key]
        deposit=read(d/'slicing'/key/'deposition.json')
        file=folder/key/'timeline.csv'
        require(job['plate']==s['sha256'] and job['gcode']==s['toolpath_sha256'] and
                job['paths']==deposit['paths_sha256'] and job['labels']==deposit['labels_sha256'] and
                digest(file)==job['timeline'],'stale video paths')
        t=np.loadtxt(file,delimiter=',',skiprows=1)
        require(t.shape==(780,7) and np.isfinite(t).all() and np.array_equal(t[:,0],np.arange(780))
                and np.diff(t[:,4]+t[:,5]).min()>=-1e-9,'invalid replay timeline')
        require(len(job['shots'])==len(CUTS)-1 and job['cuts']==list(CAMERA_CUTS),'bad camera plan')
        for i,r in enumerate(job['shots']):
            a=t[CUTS[i]:CUTS[i+1]]
            require(r['shot']==i and r['frames']==len(a) and r['first']==CUTS[i] and np.all(a[:,6]==i),
                    'shot boundary mismatch')
            if i in VISIBLE:
                require(r['mode']=='local_nozzle' and r['max_error_mm']<.001 and
                        r['label'] in s['name_labels'].values(),'bad nozzle/part association')
            elif i in LAPSES:
                require(r['mode']=='no_head_no_rail_no_cables' and np.max(a[:,1])<0 and
                        np.diff(a[:,4]).min()>0,'head visible in timelapse')
            else:
                require(np.all(a[:,4]==job['segments']) and np.all(a[:,5]==1.),'deposition during park')
    rig=proof['model']
    a=read(d/'parts/assembly.json')
    order=rig['part_order']
    mats=np.asarray(rig['matrices'])
    require(order==list(a['parts']) and mats.shape==(6,len(order),6,4) and
            np.isfinite(mats).all() and rig['max_pivot_error_mm']<.0001,'stale camera transform table')
    pose=read(d/'pose.json')
    for i in range(6):
        body=mats[i,order.index('body'),:3]
        for index,n in enumerate(order):
            relative=np.array(pose['transforms'][n]) if i>=4 else np.eye(4)
            transform=body@relative
            print_transform=transform@np.linalg.inv(a['parts'][n]['model_to_stl'])
            require(np.max(np.abs(transform-mats[i,index,:3]))<.0001 and
                    np.max(np.abs(print_transform-mats[i,index,3:]))<.0001,
                    f'{n}: video differs from assembly or print transform')
    for key,v in report['media'].items():
        file=folder/v['file']
        length=660 if key=='showcase' else 1440
        cuts=list(PRODUCT_CUTS[:-1]) if length==660 else [*CAMERA_CUTS[:-1],*[780+x for x in PRODUCT_CUTS[:-1]]]
        prefix='A1-v4.2-' if read(d.parent/'task.json')['version']=='4.2.0' else ('A1-v4.3-' if read(d.parent/'task.json')['version'].startswith('4.3.') else ('A1-v4.4-' if read(d.parent/'task.json')['version'].startswith('4.4.') else 'A1-v4.5-'))
        require(v['file']==prefix+key+'.mp4' and digest(file)==v['sha256'] and
                digest(file.with_suffix('.jpg'))==v['sample_sheet_sha256'] and v['render_match']
                and v['decoded_frames']==length and v['all_pts_valid'] and v['cut_frames']==cuts
                and v['min_inner_rms']>1.e-5 and v['audio_peak']<1.,'movie fails QA')
        if deep:require(identity(frame_signatures(file))==v['decoded_sha256'],'movie frame mismatch')
    return {key:ev['decoded_frames']for key,ev in report['media'].items()}


def audit(root,deep=False,seal=False):
    d=root/'revision'
    task=read(root/'task.json')
    cfg=read(d/'profile.json')
    validate_spec(cfg)
    require(task['revision']==cfg,'wrong revision settings')
    src,bed,pref=master_files(root)
    a=read(d/'parts/assembly.json')
    check=read(d/'search.json')
    candidates=read(d/'candidates.json')
    winner=check['winner']
    w=candidates[winner]
    old=candidates['flat']
    legacy=task.get('version')=='4.2.0'
    if not legacy:
        tests=restore_suites(d,a,cfg,candidates,check)
        require(all(r['status']=='rejected' or r.get('grid',{}).get('lost',0)==0 and
                    r.get('challenge',{}).get('lost',0)==0 for r in candidates.values()),
                'a regressing candidate was admitted')
    changes=read(d/'changes.json')
    current=local_shas(d/'parts',a)
    valid={k:v['ranking'] for k,v in candidates.items() if v['status'] in ('eligible','selected')}
    require(valid and winner==min(valid,key=valid.get) and
            [k for k,v in candidates.items() if v['status']=='selected']==[winner] and
            check['on_prior_project']==bool(task.get('prior_sha256')) and
            digest(root/'inputs'/task['input'])==task['source_sha256'],'inconsistent inputs or winner')
    require(a['source_sha256']==digest(src) and w['scene']==transforms(a) and w['status']=='selected'
            and w['reuse']==changes and current==changes['after'] and
            w['profile']==a['revision']['seams'] and all(p['sha256']==current[n] for n,p in a['parts'].items()),
            'wrong mother, parts, cut or pivot')
    require(set(changes['reprint']).isdisjoint(changes['reuse']) and
            set(changes['reprint']+changes['reuse'])==set(current) and
            all(changes['before'][n]==current[n] for n in changes['reuse']),'unsafe reuse')
    require(w['visible']['passed'] and not w['violations'] and
            all(x['percent']['retreated']<=cfg['max_loss_pct'] and x['percent']['added']<=cfg['max_add_pct']
                for x in w['visible']['regions'].values()),'visible shape deviation')
    require(w['pose']==read(d/'pose.json') and w['pose']['angles_deg']==read(root/'kits'/cfg['design']/'pose.json')
            and w['grid']['lost']==0 and not w['grid']['lost_poses'] and
            w['grid']['retained']==old['grid']['passed']>0 and
            w['grid']['samples']==old['grid']['samples'] and w['entry'] and
            len(w['neutral'])==len(current)*(len(current)-1)//2,'motion regression')
    require(check['grid_sha256']==digest(d/'pose-grid.npz'),'changed pose grid')
    from revision_motion import pose_grid
    expected,_=pose_grid(a,cfg)
    with np.load(d/'pose-grid.npz',allow_pickle=False) as angles:
        require(angles['baseline_blocked'].dtype==np.bool_ and
                len(angles['baseline_blocked'])==w['grid']['samples'] and
                int((~angles['baseline_blocked']).sum())==w['grid']['retained'] and
                all(np.array_equal(angles[k],v) for k,v in expected.items()),'substituted motion samples')
    if check['on_prior_project']:
        prior=read(d/'prior.json')
        require(prior['project_sha256']==task['prior_sha256'] and set(prior['parts'])==set(current),
                'old project mismatch')
    summary=dict(winner=winner,pose_count=w['grid']['samples'],preserved=w['grid']['retained'],
                 lost=w['grid']['lost'],reprint=changes['reprint'],reuse=changes['reuse'],
                 physical_hold='pending',production_ready=False)
    if not legacy:
        summary.update(passed=w['grid']['passed'],challenge={k:w['challenge'][k] for k in
            ('samples','baseline_passed','passed','retained','lost','gained')},
            exact_rechecks=sum(len(v['samples']) for v in read(d/'recovered.json').values()))
    if task['revision_sliced']:
        from revision_print import verify_print
        stages=verify_print(root)
        if task.get('prior_reprint_sha256'):
            prev=read(d/'previous-reprint.json')
            require(prev['previous_sha256']==task['prior_reprint_sha256'] and
                    prev['current_sha256']==stages['reprint']['sha256'],'old reprint mismatch')
            require(not prev['compatible'] or (prev['same_inventory'] and prev['same_job_settings'] and
                    prev['parts'].keys()==stages['reprint']['parts'].keys() and
                    all(r['same_shape'] and r['same_process'] and r['sample_distance_mm']<.005
                        for r in prev['parts'].values())), 'bad reprint compatibility verdict')
            summary['prior_patch_compatible']=prev['compatible']
        physical=read(d/'holding.json')
        require(physical['protocol']==cfg['pose_test'] and physical['joints']==w['pose']['load'] and physical['status']=='pending'
                and not physical['physical_measurements_carried_over'],'stale holding evidence')
        require(set(physical['configurations'])==set(stages)&{'full','reprint'},'missing posture identity')
        for k,p in physical['configurations'].items():
            require(p['geometry']==current and p['rig']==transforms(a) and
                    p['project_sha256']==stages[k]['sha256'] and p['toolpath_sha256']==stages[k]['toolpath_sha256'] and
                    p['material']==pref['material'] and p['nozzle_mm']==pref['nozzle_mm'] and p['process']==pref['process']
                    and p['print_settings']==stages[k]['settings_sha256'] and p['part_heights_mm']=={
                        n:r['layer_mm']for n,r in stages[k]['parts'].items()} and
                    p['prior_project_sha256']==(task.get('prior_sha256') if k=='reprint' else None),
                    'posture records bound to a different build')
        summary['plates']={k:dict(file=r['file'],sha256=r['sha256'],grams=r['grams'],seconds=r['seconds'])
                           for k,r in stages.items()}
    if task['revision_film']:
        summary['movies']=audit_film(d,deep)
    from revision_video import binding
    shared=dict(master_sha256=a['source_sha256'],profile_sha256=identity(cfg),raw_sha256=task['source_sha256'],
                prior_sha256=task.get('prior_sha256'),selected=winner,rig=transforms(a),parts=current,
                comparison_sha256=digest(d/'candidates.json'),pose_sha256=digest(d/'pose.json'),
                grid_sha256=check['grid_sha256'],reuse_sha256=digest(d/'changes.json'))
    if not legacy:
        from seam_preview import verify as verify_preview
        verify_preview(d,a,old,w)
        shared['appearance_sha256']=digest(d/'appearance.json')
        from clearance_relief import verify
        shared['clearance_sha256']=verify(d,a,task,candidates,check)
        margin=read(d/'clearance.json')['final']
        summary['clearance_mm']={n:item['minimum_mm'] for n,item in margin['links'].items()}
        shared.update(challenge_sha256=check['challenge_sha256'],recovered_sha256=check['recovered_sha256'],
                      decision_sha256=digest(d/'search.json'))
        if (root/'automatic.json').is_file():
            shared['automatic_sha256']=digest(root/'automatic.json')
    if task.get('prior_reprint_sha256'):shared['previous_patch']=read(d/'previous-reprint.json')
    if task['revision_sliced']:shared['print_jobs']=binding(d)['plates']
    if task['revision_film']:shared['video']=read(d/'film/qa.json')
    if seal:save(d/'identity.json',shared)
    require(shared==read(d/'identity.json'),'revision inventory changed after sealing')
    if deep:replay_geometry(root)
    summary['identity_sha256']=digest(d/'identity.json')
    return summary

def restore_suites(d,data,cfg,records,check):
    from pose_challenge import suites
    from seam_repair import local_frontier
    from revision_core import identity
    tests=suites(d,data,cfg)
    recovered=read(d/'recovered.json')
    require(digest(d/'recovered.json')==check['recovered_sha256'] and
            set(recovered)<=set(g.key for g in tests),'changed counterexample log')
    chosen=records[check['winner']]
    for suite in tests:
        key=suite.key
        suite.restore(records['flat'][key],chosen[key],check[key+'_sha256'])
        failed=set()
        for k,v in records.items():
            ev=v.get(key)
            if not ev or k=='flat':continue
            require(ev['lost']==len(ev['lost_poses']) and ev['samples']==len(suite.baseline)
                    and ev['baseline_passed']==int((~suite.baseline).sum())
                    and (ev['lost']==0 or v['status']=='rejected'),'ambiguous failure log')
            for row in ev['lost_poses']:
                i=row['sample']
                require(type(i) is int and 0<=i<len(suite.baseline) and not suite.baseline[i] and
                        row['angles']=={n:angle[i].tolist() for n,angle in suite.angles.items()}
                        and row['intersections'], 'incorrect counterexample angles or baseline')
                failed.add(i)
        require((key in recovered)==bool(failed),'missing or spurious exact counterexample checks')
        if failed:
            ids=sorted(failed)
            rec=recovered[key]
            require(rec['samples']==ids and not suite.winner[ids].any() and rec['blocked']==0 and
                    rec['checked']>0 and rec['angles_sha256']==identity(
                       {n:angle[ids].tolist() for n,angle in suite.angles.items()}),
                    'wrong recovered cases')
    if 'combined' in records:
        r=records['combined']
        expected=local_frontier({k:v for k,v in records.items() if k in
                               ('spherical','contour','inset','trial')},data)
        require(expected is not None and expected==(r['profile'],r['repair']),'unverifiable joint combination')
    return tests


def replay_geometry(root):
    """Regenerate the reference and remeasure both sets of as-exported parts in isolation."""
    import tempfile
    import trimesh as tm
    from revision_geometry import make_scene
    from revision_core import read_scene
    from revision_motion import Screen,entry_paths,pose_evidence,pose_grid,test_grid
    from revision_study import lineage
    from visible_surface import evaluate,triangles
    d=root/'revision'
    cfg=read(d/'profile.json')
    kit=root/'kits'/cfg['design']
    selected=read(d/'search.json')['winner']
    candidates=read(d/'candidates.json')
    src,_,prefs=master_files(root)
    prefs.update(min_hold_ratio=read(kit/'plan.json')['min_hold_ratio'])
    mother=tm.load_mesh(src).triangles.astype('f')
    target=read(kit/'pose.json')
    step=read(root/'task.json')['step_deg']
    with tempfile.TemporaryDirectory(prefix='ctp43-verify-') as work:
        ref=Path(work)/'reference'
        baseline=make_scene(kit,src,reference_profile(read(root/'task.json'),cfg),{},ref)
        grid,groups=pose_grid(baseline,cfg)
        blocked=None
        tests=None
        if read(root/'task.json').get('version')!='4.2.0':
            checks=read(d/'search.json')
            tests=restore_suites(d,baseline,cfg,candidates,checks)
            # Replay the winner directly from the uncut stock, not the saved winner mesh.
            rebuilt=Path(work)/'rebuilt'
            fresh=make_scene(kit,src,cfg,candidates[selected]['profile'],rebuilt)
            expected_parts=read(d/'parts/assembly.json')
            require(local_shas(rebuilt,fresh)==local_shas(d/'parts',expected_parts) and
                    transforms(fresh)==transforms(expected_parts) and
                    fresh.get('clearance_relief')==expected_parts.get('clearance_relief'),
                    'winner differs from independent stock replay')
        for key,folder in (('flat',ref),(selected,d/'parts')):
            print('[verify] replaying',key,flush=True)
            info=read(folder/'assembly.json')
            scene=read_scene(folder,info)
            evidence=candidates[key]
            measured,_=evaluate(mother,triangles(scene),baseline,cfg)
            require(measured==evidence['visible'] and transforms(info)==evidence['scene'],
                    'replayed projection or assembly mismatch')
            screen=Screen(scene,info)
            require(len(screen.neutral())==len(evidence['neutral']),'rest inventory mismatch')
            replay=pose_evidence(screen,target,step,prefs)
            original=evidence['pose']
            for n,r in replay['load'].items():
                require(np.isclose(r['required_nmm'],original['load'][n]['required_nmm'],rtol=1e-6) and
                    np.allclose(replay['markers'][n]['trajectory_mm'],original['markers'][n]['trajectory_mm'],
                                rtol=0,atol=1e-5),'motion path or moment changed')
            if tests:
                for test in tests:test.replay(screen,key=='flat')
                if key==selected:
                    from clearance_relief import measure,witnesses
                    require(measure(scene,info,cfg,witnesses(candidates,baseline))==read(d/'clearance.json')['final'],
                            'exterior clearance replay mismatch')
                    from pose_challenge import verify_recovered
                    require(verify_recovered(screen,tests,candidates,selected)==read(d/'recovered.json'),
                            'counterexample replay mismatch')
                current=tests[0].baseline
                observed=evidence['grid']
            else:
                current,observed=test_grid(screen,grid,groups,blocked)
            if key=='flat':
                with np.load(d/'pose-grid.npz',allow_pickle=False) as angles:
                    require(np.array_equal(current,angles['baseline_blocked']),'baseline feasibility changed')
                blocked=current
            else:
                require(observed['lost']==0 and observed['retained']==evidence['grid']['retained'],
                        'motion lost on independent replay')
                entry=entry_paths(screen)
                require(lineage(baseline,info,ref,folder,entry)==evidence['reuse'],
                        'assembly interfaces or reuse changed')
                require(entry.keys()==evidence['entry'].keys() and
                        all(e['samples']==evidence['entry'][n]['samples'] for n,e in entry.items()),
                        'assembly path changed')
            del screen
