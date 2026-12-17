"""Generate, slice and compare complete alternatives against a single verified master."""
from __future__ import annotations
import tempfile
from pathlib import Path
import json
import shutil

from slice_check import read, save, digest, verify
from assembly_geometry import require


def master_files(root):
    master=root/'master'
    info=read(master/'dfm_report.json')
    spec=read(master/'effective_spec.json')
    require(info['effective_spec_sha256']==digest(master/'effective_spec.json')
            and info['preferences_sha256']==digest(master/'preferences.json'),"master handoff changed")
    for name,data in info['artifacts'].items():
        require(Path(name).name==name and digest(master/name)==data['sha256'],f"changed master: {name}")
    figure,=master.glob('*_figure.stl')
    require(digest(figure)==info['figure_sha256'],'figure changed')
    return figure,spec['printer']['build_volume_mm'],read(master/'preferences.json')


def intact(root):
    """Use the untouched figure STL as the zero-cut baseline, with no base."""
    import trimesh as tm
    import numpy as np
    from split_for_print import save_plates, pack
    source,bed,_=master_files(root)
    dest=root/'kits/U'
    require(not dest.exists(),f'choose a new directory: {dest}')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as work:
        out=Path(work)
        shutil.copyfile(source,out/'body.stl')
        mesh=tm.load_mesh(out/'body.stl')
        require(mesh.is_volume and mesh.body_count==1,'not a single solid')
        pack({'body':mesh},bed)
        delta=np.array([bed[0]/2,bed[1]/2,0])-np.r_[mesh.bounds.mean(axis=0)[:2],mesh.bounds[0,2]]
        save_plates({'body':mesh},{'body':(1,delta)},out)
        save(out/'assembly.json',dict(version=1,source_sha256=digest(source),build_volume_mm=bed,
             parts=dict(body=dict(plate=1,stl_to_plate_mm=delta.tolist(),model_to_stl=np.eye(4).tolist())),
             cuts=[],assembly_order=[]))
        out.rename(dest)


def merge_prefs(master, raw):
    effective={**master,**raw,'process':{**master.get('process',{}),**raw.get('process',{})}}
    for k in ('material','nozzle_mm','density_g_cm3'):
        require(master[k]==effective[k],f"preferences conflict with master.{k}")
    for k,v in master.get('process',{}).items():
        require(effective['process'][k]==v,f"preferences conflict with master.process.{k}")
    for k in ('required','targets','holding_evidence','holding_nmm'):
        prior=master.get(k,{})
        if prior:
            extra=raw.get(k,{})
            require(isinstance(extra,dict) and all(name not in extra or extra[name]==v for name,v in prior.items()),
                    f'candidate conflicts with master.{k}')
            effective[k]={**prior,**extra}
    require(master.get('allow_hardware', True) or not effective.get('allow_hardware', True),
            'candidate conflicts with master.allow_hardware')
    require(effective.get('min_hold_ratio',1.2)>=master.get('min_hold_ratio',1),
            'candidate weakens master.min_hold_ratio')
    return effective


def candidates(root, goals, recipe=None, step=1, stance="biped", pose=None, *, auto_motion=False, reuse_intact=False):
    from split_for_print import run
    from orientation_variants import alternative
    src,bed,prefs=master_files(root)
    kit,inputs=root/'kits',root/'inputs'
    inputs.mkdir(exist_ok=True)
    if 'appearance' in goals or 'motion' in goals:
        if reuse_intact:
            require(digest(kit/'U/body.stl')==digest(src),'uncut evidence changed')
        else:intact(root)
    if 'fixed' in goals:
        run(src,None,kit/'F',bed,auto=True)
    if 'motion' not in goals: return
    # Every row may express a different explicit design brief. Default comparisons
    # keep the same hard requirements, including target poses.
    if recipe is None:
        recipe={'A':{},'D':{'regions':['waist','neck','wrists','shoulders']},'E':{'orient_from':'A'}}
        if auto_motion:
            from automatic_seams import planning_preferences
            recipe={'Auto':{'preferences':planning_preferences(prefs,stance)},**recipe}
    require(isinstance(recipe,dict) and recipe,'expected a non-empty design map')
    rejects={}
    completed=[]
    for key,cfg in recipe.items():
        require(key.isascii() and key.isalnum() and key.upper() not in ('U','F') and
                isinstance(cfg,dict) and cfg.keys()<=set(('orient_from','preferences','pose','regions')),
                f'bad design specification {key}')
        try:
            if 'orient_from' in cfg:
                parent=cfg['orient_from']
                require(len(cfg)==1 and parent in completed, f'{key}: missing parent or conflicting fields')
                plan,diag=alternative(kit/parent)
                save(inputs/f'{key}-orientation.json',diag)
                require(diag['changed'],'no improved alternate orientation')
                path=inputs/f'{key}-plan.json'
                save(path,plan)
                run(src,path,kit/key,bed,stance=stance)
            else:
                effective=merge_prefs(prefs,cfg.get('preferences',{}))
                if pose is not None:
                    require(cfg.get('pose',pose)==pose,f'{key}: conflicting pose')
                target=cfg.get('pose',pose)
                prefpath=inputs/f'{key}-prefs.json'
                save(prefpath,effective)
                posepath=None
                if target is not None:
                    posepath=inputs/f'{key}-pose.json'
                    save(posepath,target)
                run(src,None,kit/key,bed,adaptive=True,preferences=prefpath,step=step,pose_path=posepath,
                    regions=cfg.get('regions'),stance=stance)
            completed.append(key)
        except (ValueError,RuntimeError) as exc:
            rejects[key]=dict(reason=str(exc),type=type(exc).__name__)
    save(root/'search.json',dict(completed=completed,rejected=rejects))
    require(completed,f'no motion designs exported: {rejects}')


def plates(root):
    for plate in sorted((root/'master').glob('*.3mf')):
        yield 'master','main',plate,plate.parent/'slicing'/plate.stem
    for kit in sorted((root/'kits').glob('*')):
        if kit.name.startswith('.') or not kit.is_dir():continue
        for label in ['main','fit','local_fit']:
            folder=kit if label=='main' else kit/label
            for p in sorted(folder.glob('plate_*.3mf')):
                yield kit.name,label,p,kit/'slicing'/label/p.stem


def plate_record(p,dest,prefs):
    data=read(dest/'slice.json')
    require(data['source']==p.name and data['source_sha256']==digest(p),f'{p}: stale slice')
    require(data['status']=='sliced' and data['outside'] is False and (dest/'first_layer.png').is_file(),
            f'{p}: incomplete slice')
    s=data['settings']
    require(data['preset_sha256']==prefs['process']['profile_sha256'] and
            float(s['nozzle_diameter'])==prefs['nozzle_mm'] and float(s['filament_density'])==prefs['density_g_cm3']
            and float(s['layer_height'])==prefs['process']['layer_height_mm'],f'{p}: material or process changed')
    return data


def slice_all(root, studio):
    _,_,prefs=master_files(root)
    template,=(root/'master/slicer_presets').glob('*.json')
    require(digest(template)==prefs["process"]["profile_sha256"],'preset changed')
    for name,group,p,dest in plates(root):
        if not dest.exists():
            verify(p,template,dest,studio,density=prefs['density_g_cm3'])
        row=plate_record(p,dest,prefs)
        require(float(row['settings']['support_threshold_angle'])==float(read(template)['support_threshold_angle']),
                f'{p}: changed support threshold, keep experiments separate')
        print(f"{name}/{group}/{p.name}  {row['seconds']} s  {row['grams']} g",flush=True)


def summarize(root, strict=False):
    src,bed,prefs=master_files(root)
    records={}
    for key,group,p,dest in plates(root):
        row=dict(plate=p.relative_to(root).as_posix(),sha256=digest(p),kind=group,status='pending')
        if dest.exists():
            r=plate_record(p,dest,prefs)
            template,=(root/'master/slicer_presets').glob('*.json')
            expected=read(template)
            require(float(r['settings']['support_threshold_angle'])==float(expected['support_threshold_angle']),
                    f'{p}: changed support threshold, keep experiments separate')
            row.update({k:r[k] for k in ('status','grams','seconds','brim_g_est','support_g_est','flags')})
            row.update(report=(dest/'slice.json').relative_to(root).as_posix())
        require(not strict or row['status']=='sliced',f'{p}: missing slice')
        records.setdefault(key,[]).append(row)
    rows={}
    for kit in sorted((root/'kits').glob('*')):
        if not kit.is_dir() or kit.name.startswith('.'):continue
        a=read(kit/'assembly.json')
        require(a['source_sha256']==digest(src) and a['build_volume_mm']==bed,f'{kit}: stale model or printer')
        for name in a['parts']:
            require(Path(name).name==name and (kit/(name+'.stl')).is_file(),f'{kit}/{name}: missing part')
        motion=(kit/'motion_report.json').exists()
        joints=[c['child'] for c in a['cuts'] if c['joints'][0]['type'] in ('ball','hinge','swivel')]
        require(not joints or motion,f'{kit}: missing motion evidence')
        if motion:
            plan=read(kit/'plan.json')
            merge_prefs(prefs,plan)
            m=read(kit/'motion_report.json')
            r=read(kit/'physical_review.json')
            gate=read(kit/'holding_gate.json')
            require(m['holding_gate']==gate and m['source_sha256']==r['source_sha256']==a['source_sha256']
                    and m['print_rotations_deg']==plan['print_rotations_deg'],f'{kit}: inconsistent evidence')
            screen=r['printability']
            for plate in r['local_fit']['plates']:
                require((kit/plate).is_file(),f'{kit}: missing fit witness {plate}')
            if joints: require((kit/'fit/fit.md').exists(),f'{kit}: missing generic witnesses')
        else:
            import trimesh as tm
            from physical_review import print_screen
            screen=print_screen({n:tm.load_mesh(kit/(n+'.stl')) for n in a['parts']})
        plates_for=records.get(kit.name,[])
        expected={f"plate_{x['plate']:02}.3mf" for x in a['parts'].values()}
        require({Path(x['plate']).name for x in plates_for if x['kind']=='main'}==expected,f'{kit}: wrong plate set')
        def total(group):
            items=[x for x in plates_for if x['kind']==group]
            if not items or any(x['status']!='sliced' for x in items):return None
            return {k:round(sum(x[k] for x in items),3) for k in ('seconds','grams','support_g_est','brim_g_est')}
        rows[kit.name]=dict(parts=len(a['parts']),cuts=len(a['cuts']),moving=joints,
            main=total('main'),fit=total('fit'),local_fit=total('local_fit'),
            COM_outside=screen['com_outside_at_z_010'],COM_unknown=screen['unknown_at_z_010'],
            flat_lt_1=screen['flat_lt_1'],plate_count=len(expected),hardware=any(
              j['type'] in ('magnet','hinge') for c in a['cuts'] for j in c['joints']),
            standing={k:r['standing'][k]['status'] for k in ('rest','pose')} if motion else None,
            pose=m['pose']['angles_deg'] if motion else None,holding=gate['status'] if motion else 'not_applicable',
            physical_fit='pending' if a['cuts'] else 'not_applicable',cleanup_minutes=None,production_ready=False)
    # Compare only like-for-like functions. Never substitute an uncut part for demanded travel.
    for key,v in rows.items():
        v['dominated_by']=[]
        if not v['main']:continue
        def cost(x):
            return [x['parts'],x['cuts'],x['plate_count'],len(x['COM_outside'])+len(x['COM_unknown']),
                    len(x['flat_lt_1']),*(x['main'][k] for k in ['seconds','grams','support_g_est'])]
        for other,w in rows.items():
            if not w['main'] or any(v[k]!=w[k] for k in ['moving','pose','hardware','holding','standing']):continue
            if cost(w)!=cost(v) and all(a<=b for a,b in zip(cost(w),cost(v))): v['dominated_by'].append(other)
    require(set(records)==set(rows)|{'master'}, 'a kit or master has no corresponding plates')
    result=dict(source_sha256=digest(src),designs=rows,plates=records,production_ready=False,
                note='Tool times and mass are slicer estimates. Cleanup time needs an actual print.')
    save(root/'comparison.json',result)
    return result
