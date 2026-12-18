"""Build and independently read back the manufacturing variant of the selected assembly."""
from __future__ import annotations
from pathlib import Path
import shutil, tempfile, zipfile, io
import numpy as np
import trimesh as tm
import a1_project as ap
from assembly_geometry import require
from revision_core import read,save,digest,identity,validate_mesh,joints,read_scene
from compare_kits import master_files
from revision_print import base_only
from route44 import selected
from guard45 import match_parts,restored,seam_guard,base_guard,motion_guard
from standing46 import delivered_standing, standing_issues
from fit45 import optimize
from path45 import paint,audit


def grouped(meshes,bed):
    """Prefer one bed. Split only when shelf packing at the normal clearance fails."""
    def fits(models):
        try:ap._arrange(models,bed)
        except ValueError:return False
        return True
    if fits(meshes):return [meshes]
    groups=[]
    for n in sorted(meshes,key=lambda n:-np.prod(meshes[n].extents[:2])):
        for group in groups:
            if fits({**group,n:meshes[n]}):
                group[n]=meshes[n]
                break
        else:
            require(fits({n:meshes[n]}),f'{n} exceeds native build area')
            groups.append({n:meshes[n]})
    return groups


def layers_for(rig,task,prefs):
    # Finer layers on vertical neck balls only. Larger axial pivots retain the normal pitch.
    cfg=task.get('revision') or {}
    if task.get('seam_mode')=='explicit':return dict(cfg.get('layer_overrides',{}))
    limit=prefs['process']['layer_height_mm']
    return {n:round(.2*prefs['nozzle_mm'],3) for n,c in joints(rig).items()
            if c['joints'][0]['type']=='ball' and c['normal'][2]>.8 and limit>.2*prefs['nozzle_mm']}


def selection(root):
    key=selected(root)
    require(key,'no selected kit')
    folder=root/key
    rig=read(folder/'assembly.json')
    posefile=root/'revision/pose.json' if key=='revision/parts' else folder/'motion_report.json'
    pose=read(posefile) if posefile.exists() else {}
    pose=pose.get('pose',pose)
    items={k:tm.load_mesh(folder/(k+'.stl')) for k in rig['parts']}
    return key,rig,items,pose


def cohort(root,rig,models,fit,pose,prefs,*,v46=False):
    key,_,selected_meshes,_=selection(root)
    intended=restored(selected_meshes,rig)
    scene=restored(models,rig)
    original=None
    if key=='revision/parts':
        design=read(root/'revision/profile.json')['design']
        original=read_scene(root/'kits'/design)
    task=read(root/'task.json')
    current=v46 or task.get('workflow')=='4.6'
    results=dict(seams=seam_guard(intended,scene,rig,prefs['nozzle_mm'],original),
                 base=base_guard(root,scene,models.get('base'),v46=current))
    print('[delivery] checking entry, mixed pairs and pose regression',flush=True)
    results.update(motion_guard(root,rig,models,fit,pose,prefs,v46=current))
    if current:
        results['standing']=delivered_standing(rig,models,pose,task['stance'])
    return results


def _moving_mesh(m): # canonical solid that will be read from the stored STL
    return tm.load_mesh(io.BytesIO(m.export(file_type='stl')),file_type='stl')


def projected(rig,raw,prefs):
    primary,extras,fit=optimize(rig,raw,nozzle_mm=prefs['nozzle_mm'],layer_mm=prefs['process']['layer_height_mm'])
    require(set(primary)==set(raw) and not set(primary)&set(extras),'fit inventory mismatch')
    models={n:validate_mesh(_moving_mesh(m) if n in fit['changed'] or n in extras else m,n)
            for n,m in (primary|extras).items()}
    return models,fit


def work_settings(root):
    # Source of machine settings is always a native job from the SAME run.
    if read(root/'task.json').get('revision'):
        folder=root/'revision'
        source=folder/'plates'/read(folder/'plates.json')['full']['file']
    else:
        folder=root/'native'
        source=folder/read(folder/'plates.json')['plate_01']['geometry']['file']
    _,settings,version=ap.load_plate(source)
    return settings,version


def export(root,dest,work,studio,models,rig,fit,layers,prefs,*,role='fit'):
    template,=(root/'master/slicer_presets').glob('*.json')
    bed=rig['build_volume_mm']
    settings,version=work_settings(root)
    plates={}
    workflow_version='4.6' if role=='reprint' else read(root/'task.json').get('workflow','4.5')
    require(workflow_version in ('4.5','4.6'),'unsupported delivery workflow')
    for i,group in enumerate(grouped(models,bed),1):
        key=f'plate_{i:02d}'
        project=dest/f'A1-v{workflow_version}-{role}-{i:02d}.3mf'
        overrides={k:v for k,v in layers.items() if k in group}
        print('[delivery]',project.name,list(group),flush=True)
        ap.write_project(project,group,settings,version,overrides,bed)
        painted=paint(project,rig,group,fit)
        check=ap.inspect_native(project,group,settings,overrides,bed)
        require(check['sha256']==painted['project_sha256'],'paint record does not match project')
        folder=dest/key
        job=work/key
        ev=ap.native_slice(project,studio,template,job,folder,prefs['density_g_cm3'])
        require(ev['source_sha256']==check['sha256'],'Studio sliced the wrong plate')
        path=audit(project,job,rig,group,fit)
        require(path['gcode_sha256']==ev['toolpath_sha256'] and path['project_sha256']==check['sha256'],
                'mismatched toolpath audit')
        save(folder/'paint.json',painted)
        save(folder/'paths.json',path)
        # Retain the actual compressed slice for replay. Never link this file as a print project.
        shutil.copyfile(job/'check.3mf',folder/'slice-evidence.zip')
        plates[key]=dict(**check,overrides=overrides,grams=ev['grams'],seconds=ev['seconds'],
            flags=painted['flags']+path['flags'],paths=path['status'],gcode=path['gcode_sha256'],
            evidence={n:digest(folder/n)for n in ('slice.json','paths.json','paint.json','slice-evidence.zip')})
        print('[delivery]',key,path['status'],ev['grams'],ev['seconds'],plates[key]['flags'],flush=True)
    return plates


def readback(dest,plates):
    out={}
    for k,r in plates.items():
        file=dest/r['file']
        require(digest(file)==r['sha256'],'3MF changed since slicing')
        rows,_,_=ap.load_plate(file)
        require(set(rows)==set(r['parts']) and not rows.keys()&out.keys(),'duplicate or missing plate component')
        out.update({name:p['mesh'] for name,p in rows.items()})
    return out


def verify_plates(root,dest,plates,models,rig,fit,layers,prefs,deep):
    names=[n for p in plates.values() for n in p['parts']]
    require(bool(models) and len(names)==len(models) and set(names)==set(models),
            'missing or duplicate plate inventory')
    settings,version=work_settings(root)
    require(set(dest.glob('*.3mf'))=={dest/p['file'] for p in plates.values()},'unexpected native projects')
    for key,record in plates.items():
        folder=dest/key
        file=dest/record['file']
        for n,s in record['evidence'].items():
            require(digest(folder/n)==s,'inspection evidence changed: '+n)
        group={k:models[k]for k in record['parts']}
        overrides={k:v for k,v in layers.items() if k in group}
        inspect=ap.inspect_native(file,group,settings,overrides,rig['build_volume_mm'])
        require(all(record[n]==v for n,v in inspect.items()) and overrides==record['overrides'],'plate changed')
        ev=read(folder/'slice.json')
        path=read(folder/'paths.json')
        painted=read(folder/'paint.json')
        require(ev['source_sha256']==path['project_sha256']==painted['project_sha256']==digest(file)
                and ev['toolpath_sha256']==path['gcode_sha256']==record['gcode']
                and ev['archive_sha256']==record['evidence']['slice-evidence.zip']
                and ev['model_object_count']==ev['first_layer_model_count']==len(group)
                and set(ev['labels'])==set(group) and not ev['outside'] and not ev['flags']
                and ev['status']=='sliced' and ev['preset_sha256']==prefs['process']['profile_sha256']
                and record['flags']==painted['flags']+path['flags'] and record['paths']==path['status']
                and ev['grams']==record['grams'] and ev['seconds']==record['seconds'],
                'stale path, geometry or slicing evidence')
        if deep:
            with tempfile.TemporaryDirectory() as tmp:
                w=Path(tmp)
                shutil.copyfile(folder/'slice-evidence.zip',w/'check.3mf')
                with zipfile.ZipFile(w/'check.3mf') as z:
                    member,=[n for n in z.namelist() if n.endswith('.gcode')]
                    with z.open(member) as src,(w/'plate_1.gcode').open('wb') as out:shutil.copyfileobj(src,out)
                require(digest(w/'plate_1.gcode')==record['gcode'],'path replay differs')
                replay=audit(file,w,rig,group,fit)
                require(replay==path,'local toolpath audit changed')
                # Reconstruct support paint from the intended solids, including object options.
                blank=w/file.name
                ap.write_project(blank,group,settings,version,overrides,rig['build_volume_mm'])
                fresh=paint(blank,rig,group,fit)
                require({k:v for k,v in fresh.items() if k!='project_sha256'}==
                        {k:v for k,v in painted.items() if k!='project_sha256'},'unexpected support mask')
                with zipfile.ZipFile(file) as z,zipfile.ZipFile(blank) as regenerated:
                    require(set(z.namelist())==set(regenerated.namelist()) and
                            all(z.read(n)==regenerated.read(n) for n in z.namelist()),'reconstructed job differs')


def reviews(task,fit,mechanics,plates):
    issues=list(fit['review'])
    if not plates:issues.append('no local slice, extrusion checks not performed')
    if mechanics.get('review'):issues.append(mechanics['review'])
    if task.get('workflow')=='4.6' or 'standing' in mechanics:
        screen=mechanics.get('standing')
        require(screen and screen['stance']==task['stance'],'missing or mismatched standing evidence')
        issues.extend(standing_issues(screen))
    for k,r in plates.items():
        issues.extend(k+': '+str(f) for f in r['flags'])
        if r['paths']=='review' and not r['flags']:issues.append(k+': local path review')
    for k,r in task.get('goal_status',{}).items():
        if r['state'] in ('blocked','review') and k in ('base','motion','seams'):issues.append(k+': '+r['reason'])
    return issues


def generate(root,work,studio):
    key,rig,raw,pose=selection(root)
    _,bed,prefs=master_files(root)
    task=read(root/'task.json')
    layers=layers_for(rig,task,prefs)
    dest=root/'delivery'
    parts=dest/'parts'
    parts.mkdir(parents=True)
    models,fit=projected(rig,raw,prefs)
    base=base_only(root)
    require(not models.keys()&base.keys(),'reserved base name')
    models.update(base)
    print('[delivery] changed',fit['changed'],'review',fit['review'],flush=True)
    save(dest/'fit.json',fit)
    assembly=read(root/key/'assembly.json')
    for n,m in models.items():
        path=parts/(n+'.stl')
        if n in raw and n not in fit['changed']:shutil.copyfile(root/key/path.name,path)
        else:m.export(path)
        models[n]=validate_mesh(tm.load_mesh(path),n)
        if n in assembly['parts']:
            row=assembly['parts'][n]
            for obsolete in ['plate','stl_to_plate_mm','bed_contact_mm2','overhang_gt45_pct','collapsed_faces_removed']:
                row.pop(obsolete,None)
            row.update(sha256=digest(path),triangles=len(models[n].faces),volume_mm3=float(models[n].volume),
                       size_mm=models[n].extents.tolist())
    # Joint records are nominal mating dimensions. New dimensions, clips and alternate pins are in fit.json.
    assembly['manufacturing']=dict(source=key,fit_sha256=digest(dest/'fit.json'),
        nominal_dimensions=True,alternates=fit['pin_groups'])
    save(parts/'assembly.json',assembly)
    if pose:save(parts/'motion_report.json',dict(pose=pose))
    plates=export(root,dest,work,studio,models,rig,fit,layers,prefs) if studio else {}
    actual=readback(dest,plates) if plates else models
    match_parts(models,actual)
    results=cohort(root,rig,actual,fit,pose,prefs)
    save(dest/'geometry.json',results)
    issues=reviews(task,fit,results,plates)
    summary=dict(schema=2 if task.get('workflow')=='4.6' else 1,source=key,source_sha256=task['source_sha256'],rig_sha256=digest(root/key/'assembly.json'),
        assembly_sha256=digest(parts/'assembly.json'),fit_sha256=digest(dest/'fit.json'),
        geometry_sha256=digest(dest/'geometry.json'),physical_tested=False,layer_overrides=layers,
        files={k:digest(parts/(k+'.stl')) for k in models},plates=plates,
        status='review' if issues else 'digitally_checked',review=issues)
    save(dest/'summary.json',summary)


def verify_delivery(root,deep=False):
    dest=root/'delivery'
    summary=read(dest/'summary.json')
    key,rig,raw,pose=selection(root)
    _,_,prefs=master_files(root)
    task=read(root/'task.json')
    layers=layers_for(rig,task,prefs)
    fit=read(dest/'fit.json')
    results=read(dest/'geometry.json')
    current=task.get('workflow')=='4.6'
    require(summary.get('schema')==(2 if current else 1),'wrong delivery schema')
    require(summary['source']==key and summary['source_sha256']==task['source_sha256']
            and summary['rig_sha256']==digest(root/key/'assembly.json')
            and summary['assembly_sha256']==digest(dest/'parts/assembly.json')
            and summary['fit_sha256']==digest(dest/'fit.json') and summary['geometry_sha256']==digest(dest/'geometry.json')
            and summary['layer_overrides']==layers and summary['physical_tested'] is False,'inconsistent delivery')
    models={}
    for k,s in summary['files'].items():
        p=dest/'parts'/(k+'.stl')
        require(digest(p)==s,'changed part '+k)
        models[k]=tm.load_mesh(p)
    binding=read(dest/'parts/assembly.json')
    require(binding['cuts']==rig['cuts'] and set(binding['parts'])==set(rig['parts']) and
        all(row['model_to_stl']==rig['parts'][n]['model_to_stl'] and
            row['sha256']==summary['files'][n] for n,row in binding['parts'].items()),'changed assembly frame')
    actual=readback(dest,summary['plates']) if summary['plates'] else models
    match_parts(models,actual)
    if current:
        from motion46 import verify_motion_evidence
        verify_motion_evidence(results,rig,pose)
        require(results.get('physical_verified') is False,'unexpected physical evidence')
        require(bool(summary['plates']) == bool(task['slicing_requested']), 'missing or unexpected delivery plates')
        require(results.get('standing')==delivered_standing(rig,actual,pose,task['stance']),
                'standing evidence does not match delivered parts')
        if pose:
            require(read(dest/'parts/motion_report.json')==dict(pose=pose),'different delivered pose')
        if (root/'routing.json').exists():
            final=read(root/'final/assembly-review.json')
            require(final['delivery']==digest(dest/'summary.json') and final['standing']==results['standing'],
                    'final and delivered standing evidence differ')
    if summary['plates']:verify_plates(root,dest,summary['plates'],models,rig,fit,layers,prefs,deep)
    if deep:
        projected_meshes,recomputed=projected(rig,raw,prefs)
        require(recomputed==fit,'retention recipe no longer reproduces')
        expected=projected_meshes|base_only(root)
        for n in list(expected):
            if n not in raw or n in fit['changed']:expected[n]=_moving_mesh(expected[n])
        match_parts(expected,actual)
        require(results==cohort(root,rig,actual,fit,pose,prefs),'assembly regression no longer reproduces')
    issues=reviews(task,fit,results,summary['plates'])
    require(issues==summary['review'] and summary['status']==('review' if issues else 'digitally_checked'),
            'incorrect delivery verdict')
    return dict(status=summary['status'],review=issues,plates=summary['plates'],sha256=digest(dest/'summary.json'))
