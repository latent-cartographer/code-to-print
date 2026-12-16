"""Mixed-layer A1 handoff, same-orientation witnesses and process-dependent identities."""
from __future__ import annotations

from functools import partial
import io
from pathlib import Path
import zipfile
from xml.etree import ElementTree as ET

import numpy as np
import trimesh as tm

from a1_project import (CONFIG, MAIN, deviation, load_plate, write_project, inspect_native, native_slice)
from adaptive_fit import _coupon, DEFAULTS
from articulated_build import moving_cut
from articulated_swivel import make_swivel
from assembly_geometry import Assembly, Solid, require
from path_evidence import extract
from physical_review import review_kit
from revision_core import (digest,identity,joints,local_shas,read,save,transforms,validate_mesh)
from revision_geometry import apply_lands
from split_for_print import orient
import slice_check as slicer


def settings_for(root,prior,studio,template,scratch):
    if prior:
        rows,settings,version=load_plate(prior)
        return settings,version,rows
    # Build a clean Bambu template from the current printer preset for a first run.
    source=next((root/'kits/U').glob('plate_*.3mf'))
    path=scratch/'preset'
    path.mkdir()
    slicer.launch(studio,source,path,template)
    slicer.check_profile(path,template)
    with zipfile.ZipFile(path/'check.3mf')as z:
        import json
        settings=json.loads(z.read(CONFIG))
        version=ET.fromstring(z.read(MAIN)).find('./{*}metadata[@name="Application"]').text
    return settings,version,{}


def samples(root,d,cfg,assembly):
    original=read(root/'kits'/cfg['design']/'plan.json')
    by_child={c['child']:c['joints'][0] for c in original['cuts']}
    physical=review_kit(d/'parts',read(root/'task.json')['stance'],combined=True)
    local=physical['local_fit']
    require(not local['skipped'] and len(local['pairs'])==len(joints(assembly)),
            f'incomplete local witnesses: {local["skipped"]}')
    # Repack all local and universal pairs in a single native project.
    coupons={}
    owners={}
    generic=d/'parts/fit'
    generic.mkdir()
    for i,pair in enumerate(local['pairs'],1):
        n=pair['child']
        cut=joints(assembly)[n]
        for file,info in pair['parts'].items():
            coupons[file]=tm.load_mesh(d/'parts/local_fit'/(file+'.stl'))
            owners[file]=info['original_part']
        kind=pair['type']
        opts={**DEFAULTS[kind],**by_child[n].get('options',{})}
        wall=original['min_wall_mm']
        if kind=='swivel' and n in cfg.get('swivels',{}):
            block=Solid.cube([15,15,24],center=True)
            a=Assembly({'body':block})
            plane=dict(parent='body',child='tip',origin_mm=[0,0,0],normal=[0,0,1],x_axis=[1,0,0],
                       joints=[dict(type=kind,options=opts)])
            moving_cut(a,plane,wall,builder=partial(make_swivel,crown=cfg['swivels'][n]))
            meshes={key:orient(a.parts[key],[angle,0,0],None)[0]for key,angle in [('body',0),('tip',180)]}
        else:
            j,meshes,_=_coupon(kind,opts,wall)
            spec=cfg['ball_joints'].get(n,{})
            if 'land_gap_mm' in spec:
                ref=dict(normal=[0,0,1],x_axis=[1,0,0],joints=[j],child='tip')
                # A horizontal back face is at half block height, recovered from the cut plane.
                transform=tm.transformations.euler_matrix(np.pi,0,0)
                transform[2,3]=meshes['tip'].bounds[1,2]
                meshes['tip']=apply_lands(meshes['tip'],ref,transform,spec['land_gap_mm'])
        for key,side in [('body','parent'),('tip','child')]:
            file=f'generic_{i:02d}_{kind}_{side}'
            path=generic/(file+'.stl')
            meshes[key].export(path)
            coupons[file]=validate_mesh(tm.load_mesh(path),file)
            owners[file]=cut[side]
    return coupons,owners


def base_only(root):
    items=list((root/'master').glob('*_base_socketed.stl'))
    if not items:return {}
    from revision_core import to_mesh,to_solid
    original=tm.load_mesh(items[0])
    require(original.is_volume and original.body_count==1,'disconnected base')
    m=validate_mesh(to_mesh(to_solid(original).simplify(1.e-5)),'base')
    require(abs(m.volume-original.volume)<.0005 and np.max(np.abs(m.bounds-original.bounds))<.0001,
            'base changed during removal of collinear facets')
    m.apply_translation([0,0,-m.bounds[0,2]])
    return {'base':m}


def compare_reprint(old,new):
    """Compare old and new patch parts in their actual bed orientation and disregard XY layout."""
    import numpy as np
    a,original,_=load_plate(old)
    b,latest,_=load_plate(new)
    result=dict(previous_sha256=digest(old),current_sha256=digest(new),
                same_job_settings=original==latest,same_inventory=a.keys()==b.keys(),parts={},
                method="bidirectional vertices and triangle centres, bed frame, XY translation only",
                physical_verified=False)
    for n in sorted(b.keys() & a.keys()):
        m,p=[u[n]['mesh'].copy().apply_translation(u[n]['translation']) for u in (a,b)]
        offset=p.bounds.mean(axis=0)-m.bounds.mean(axis=0)
        offset[2]=0.
        m.apply_translation(offset)
        err=deviation(m,p)
        delta=float(abs(m.volume-p.volume))
        aligned=err<.005 and delta<max(.01,p.volume*2e-5)
        result['parts'][n]=dict(same_shape=bool(aligned),same_process=a[n]['options']==b[n]['options'],
            translation_mm=offset.tolist(),sample_distance_mm=err,volume_change_mm3=delta)
    result['compatible']=bool(result['same_job_settings'] and result['same_inventory'] and
           all(v['same_shape'] and v['same_process'] for v in result['parts'].values()))
    return result


def generate(root,studio,prior,work,previous_reprint=None):
    d=root/'revision'
    cfg=read(d/'profile.json')
    plan=read(root/'kits'/cfg['design']/'plan.json')
    template,=(root/'master/slicer_presets').glob('*.json')
    prefs=read(root/'master/preferences.json')
    settings,version,old=settings_for(root,prior,studio,template,work)
    data=read(d/'parts/assembly.json')
    bed=data['build_volume_mm']
    require(bed==[256,256,256] and prefs['nozzle_mm']==.4 and prefs['material']=='PLA',
            'this mixed-layer revision adapter requires A1 0.4 mm PLA')
    pose=read(d/'pose.json')
    save(d/'parts/motion_report.json',dict(source_sha256=data['source_sha256'],pose=pose))
    full={n:tm.load_mesh(d/'parts'/(n+'.stl'))for n in old or data['parts']}
    delta=read(d/'changes.json')
    check=read(d/'search.json')
    groups={'full':full}
    if check['on_prior_project'] and delta['reprint'] and delta['reuse']:
        groups['reprint']={n:m for n,m in full.items() if n in delta['reprint']}
    groups['samples'],owners=samples(root,d,cfg,data)
    base=base_only(root)
    if base:groups['base']=base
    save(d/'samples.json',dict(parts=owners,hashes={n:digest(_part_file(d,n)) for n in owners}))
    stages={}
    overrides=cfg.get('layer_overrides',{})
    require(overrides.keys()<=full.keys() and all(.08<=v<=.24 for v in overrides.values()),'bad layer overrides')
    plates=d/'plates'
    plates.mkdir()
    for key,meshes in groups.items():
        print('[revision] native A1 project',key,len(meshes),flush=True)
        layers={n:overrides[owners.get(n,n)]for n in meshes if owners.get(n,n) in overrides}
        file=plates/('A1-v4.3-'+key+'.3mf')
        layout=None
        if key=='full' and old:
            layout={n:(p['mesh'].bounds.mean(axis=0)+p['translation'])[:2] for n,p in old.items()}
        native=write_project(file,meshes,settings,version,layers,bed,layout=layout)
        dest=d/'slicing'/key
        job=work/key
        ev=native_slice(file,studio,template,job,dest,prefs['density_g_cm3'])
        obs=extract(job,dest,ev,native,data if key in ('full','reprint') else None)
        stages[key]=dict(**native,layer_overrides=layers,toolpath_sha256=ev['toolpath_sha256'],
                         name_labels=ev['labels'],deposition_sha256=digest(dest/'deposition.json'),
                         slice_sha256=digest(dest/'slice.json'),grams=ev['grams'],seconds=ev['seconds'])
        print('[revision]',key,ev['grams'],'g',ev['seconds'],'s',obs['counts']['segments'],'segments',flush=True)
    save(d/'plates.json',stages)
    if previous_reprint:
        require('reprint' in stages,'no matching reprint subset')
        ev=compare_reprint(previous_reprint,plates/stages['reprint']['file'])
        save(d/'previous-reprint.json',ev)
    ctx={}
    for key in ('full','reprint'):
        if key not in stages:continue
        stage=stages[key]
        ctx[key]=dict(geometry=delta['after'],rig=transforms(data),project_sha256=stage['sha256'],
                     toolpath_sha256=stage['toolpath_sha256'],print_settings=stage['settings_sha256'],
                     process=prefs['process'],material=prefs['material'],nozzle_mm=prefs['nozzle_mm'],
                     part_heights_mm={n:v['layer_mm']for n,v in stage['parts'].items()},
                     prior_project_sha256=read(d/'prior.json')['project_sha256'] if key=='reprint' else None)
    save(d/'holding.json',dict(configurations=ctx,protocol=cfg['pose_test'],joints=pose['load'],
         min_hold_ratio=plan['min_hold_ratio'],status='pending',physical_measurements_carried_over=False))
    return stages


def _part_file(d,n):
    return d/'parts'/('local_fit' if n.startswith('local_') else 'fit')/(n+'.stl')


def verify_print(root):
    d=root/'revision'
    stages=read(d/'plates.json')
    data=read(d/'parts/assembly.json')
    delta=read(d/'changes.json')
    require(local_shas(d/'parts',data)==delta['after'],'STLs changed after revision study')
    samples=read(d/'samples.json')
    owners=samples['parts']
    require(set(owners.values())<=set(data['parts']) and samples['hashes']=={
            n:digest(_part_file(d,n)) for n in owners}, 'sampling provenance changed')
    physical=read(d/'parts/physical_review.json')
    local=physical['local_fit']
    require(physical['source_sha256']==data['source_sha256'] and local['combined'] and
            not local['skipped'] and len(owners)==2*local['part_count']==4*len(joints(data)),
            'local sample coverage changed')
    for pair in local['pairs']:
        for item,row in pair['parts'].items():
            require(owners[item]==row['original_part'] and row['source_stl_sha256']==delta['after'][owners[item]],
                    'local witness came from a different assembly')
    roles={'full':set(data['parts']),'samples':set(owners)}
    if (d/'prior.json').exists() and delta['reprint'] and delta['reuse']:roles['reprint']=set(delta['reprint'])
    if base_only(root):roles['base']={'base'}
    require(roles.keys()==stages.keys(),'incomplete revision inventory')
    profile=read(d/'profile.json')
    import json
    for key,expected in roles.items():
        s=stages[key]
        file=d/'plates'/s['file']
        folder=d/'slicing'/key
        require(s['sha256']==digest(file) and set(s['parts'])==expected,'stale plate')
        overridden=profile.get('layer_overrides',{})
        require(s['layer_overrides']=={n:overridden[owners.get(n,n)] for n in expected
                if owners.get(n,n) in overridden},'project uses obsolete per-object heights')
        with zipfile.ZipFile(file)as z:
            settings=json.loads(z.read(CONFIG))
            require(not any('.gcode' in n.lower()for n in z.namelist()),'do not ship machine toolpaths')
        if key=='base':meshes=base_only(root)
        else:
            meshes={n:tm.load_mesh(_part_file(d,n)if key=='samples' else d/'parts'/(n+'.stl'))for n in expected}
        inspected=inspect_native(file,meshes,settings,s['layer_overrides'],data['build_volume_mm'])
        require(all(s[k]==v for k,v in inspected.items()),'inconsistent native plate')
        ev=read(folder/'slice.json')
        obs=read(folder/'deposition.json')
        require(digest(folder/'slice.json')==s['slice_sha256'] and digest(folder/'deposition.json')==s['deposition_sha256']
                and ev['source_sha256']==obs['project_sha256']==s['sha256']
                and ev['toolpath_sha256']==obs['toolpath_sha256']==s['toolpath_sha256']
                and ev['labels']==s['name_labels'] and ev['status']=='sliced'
                and not ev['flags'] and not ev['outside'] and ev['first_layer_model_count']==len(expected),
                'stale or incomplete native slice')
        require(set(obs['layers'])==expected and all(obs['layers'][n]['step_mm']==s['parts'][n]['layer_mm']
                and obs['layers'][n]['subsequent_intervals']>0 and obs['layers'][n]['first_z_mm']==.2
                and obs['layers'][n]['label']==s['name_labels'][n] for n in expected),'mixed layers not verified')
        require(ev['seconds']==s['seconds'] and ev['grams']==s['grams'] and s['settings_sha256']==stages['full']['settings_sha256'],
                'inconsistent reported process or estimates')
    require(set((d/'plates').glob('*.3mf'))=={d/'plates'/x['file'] for x in stages.values()},
            'unexpected revision plate')
    return stages
