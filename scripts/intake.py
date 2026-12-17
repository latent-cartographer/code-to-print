"""Auditable handoff between a vision-capable agent, image and mesh tools, and local 3D validation."""
from __future__ import annotations
import argparse, json, shutil, sys, hashlib,re
from pathlib import Path
from slice_check import digest, save, read
from assembly_geometry import require
from feature_contract import validate, prompt, checklist, check_review, retry_prompt
from master_spec import read_object

IMAGES=('.jpg','.jpeg','.png','.webp','.bmp','.tiff')
STAGES=('hero','sheet','mesh','final')
def validate_goals(goals):
    require(type(goals) is list and len(set(goals))==len(goals) and goals and
            (goals==['auto'] or set(goals)<={'appearance','motion','fixed','video'}),'choose auto alone or specific goals')

def origin(root,info,path,mode):
    """Bind declared engine provenance to this four-view set and the returned asset."""
    views=root/info['sheet']/'views'
    index={p.name:digest(p) for p in sorted(views.glob('0*.png'))}
    require(len(index)==4,'four inputs required')
    report=dict(engine=mode,source_sha256=info['source_sha256'],views=index,output_sha256=digest(path))
    if mode=='local_mvl':
        from local_mvl import SHA, ENGINE, STEPS, GUIDANCE, RES, SEED
        proof=read_object(path.parent/'reconstruction.json')
        require(proof['sha256']==digest(path) and proof['input']==dict(source_sha256=info['source_sha256'],views=index,
            weights=SHA,engine=ENGINE,steps=STEPS,guidance=GUIDANCE,seed=SEED,grid=RES),'local inference evidence mismatch')
        report['local_inference']=proof
    return report

def begin(path,root,goals):
    from PIL import Image
    validate_goals(goals)
    require(path.is_file() and path.suffix.lower() in IMAGES,'expected one original image')
    with Image.open(path) as im:
        im.verify()
    require(not root.exists(),'choose an unused intake directory')
    root.mkdir(parents=True)
    source='source'+path.suffix.lower()
    shutil.copyfile(path,root/source)
    save(root/'intake.json',dict(schema=1,source=source,source_sha256=digest(root/source),goals=goals,
        phase='observations',events=[],provenance='vision_agent_and_geometry_engine'))
    print('Observe the original. Record only visible features with ctp intake DIR observe observations.json')

def files(root,names):
    result={}
    for f in sorted(names):
        require(isinstance(f,str) and not Path(f).is_absolute() and '..' not in Path(f).parts and
                f==Path(f).as_posix(),'invalid relative evidence')
        path=(root/f).resolve()
        require(path.is_relative_to(root.resolve()) and path.is_file(),'missing local evidence')
        result[f]=digest(path)
    return result

def check(root,ready=False):
    info=read_object(root/'intake.json')
    require(info['schema']==1 and info['source'] in {'source'+s for s in IMAGES} and
            files(root,[info['source']])[info['source']]==info['source_sha256'],'original changed')
    validate_goals(info['goals'])
    phase='observations'
    selected={}
    pending=None
    seen=set()
    for event in info['events']:
        index=event['files']
        after=event['after']
        require(index and phase==event['before'] and files(root,index)==index and not seen.intersection(index),
                'input stage changed')
        seen.update(index)
        if phase=='observations':
            require(after=='hero' and set(index)=={'observed.json','hero.txt','sheet.txt'},'missing source observations')
            d=validate(read_object(root/'observed.json'))
            require(all((root/(k+'.txt')).read_text()==prompt(d,k) for k in ('hero','sheet')),'modified prompt')
        elif phase in STAGES[:3]:
            folders={Path(f).parts[0] for f in index}
            require(len(folders)==1,'ambiguous input folder')
            folder=next(iter(folders))
            require(re.fullmatch(phase+r'-[1-9][0-9]*',folder),'unexpected asset folder')
            if after==phase:
                require(folder+'/blocked.json' in index and read(root/folder/'blocked.json')['issues'],'no failure evidence')
            else:
                require(after=='review_'+phase and folder+'/check.json' in index,'missing review')
                receipt=read_object(root/folder/'check.json')
                names=receipt['files']
                require(set(names)==set(index)-{folder+'/check.json'} and
                        receipt==load_review(root,d,phase,names),'unbound inspection')
                if phase=='mesh':
                    data=read(root/folder/'fidelity.json')
                    raw,=[t for t in names if Path(t).stem=='raw']
                    engine=read_object(root/folder/'engine.json')
                    require(engine.get('repaired_sha256',engine['output_sha256'])==index[raw] and
                        engine['source_sha256']==info['source_sha256'] and
                        engine['views']=={p.name:digest(p) for p in (root/selected['sheet']/'views').glob('0*.png')},
                        'unbound engine provenance')
                    if 'repaired_sha256' in engine:
                        log=read_object(root/folder/'repair.json')
                        require(log['preserved']+'/raw.glb' in seen and log['output_sha256']==index[raw] and
                                digest(root/log['preserved']/'raw.glb')==log['input_sha256']==engine['output_sha256'],'repair changed')
                    require(not data['blocking'] and index[raw]==data['sha256'],'unverified mesh')
                elif phase=='sheet':
                    require(not read(root/folder/'projection.json')['blocking'],'unverified projections')
                pending=folder
        else:
            require(phase in ('review_hero','review_sheet','review_mesh') and pending is not None,'stage order')
            stage=phase.split('_')[1]
            key=pending+'/result.json'
            require(key in index,'review not on this asset')
            result=read_object(root/key)
            issues=check_review(d,result['observation'],stage,receipt['evidence_sha256'])
            require(result['issues']==issues and result['accepted'] is (not issues),'wrong decision')
            expected=stage if issues else dict(hero='sheet',sheet='mesh',mesh='ready')[stage]
            require(after==expected,'invalid review transition')
            if not issues:selected[stage]=pending
            pending=None
        phase=after
    require(phase==info['phase'] and (not ready or phase=='ready'),'unresolved or inconsistent input gates')
    require(all(selected.get(stage)==info.get(stage) for stage in STAGES) and pending==info.get('pending'),
            'asset selection changed')
    return info

def approved_mesh(root):
    info=check(root,ready=True)
    names=read(root/info['mesh']/'check.json')['files']
    path,=[root/t for t in names if Path(t).stem=='raw' and Path(t).suffix in ('.glb','.stl','.obj')]
    return path

def record(root,info,new,names):
    info['events'].append(dict(before=info['phase'],after=new,files=files(root,names)))
    info['phase']=new
    save(root/'intake.json',info)
    print('next:',new)

def review_key(root,fileset):
    return hashlib.sha256(json.dumps(files(root,fileset),sort_keys=True).encode()).hexdigest()

def load_review(root,d,stage,names):
    return dict(stage=stage,evidence_sha256=review_key(root,names),files=names,
        feature_order=[f['name'] for f in d['features']],checks=checklist(d,stage))

def reject(root,info,d,folder,issues):
    phase=info['phase']
    dest=root/folder
    if phase in ('hero','sheet'):
        (dest/'retry.txt').write_text(retry_prompt(d,phase,issues))
    save(dest/'blocked.json',dict(accepted=False,issues=issues))
    names=[f.relative_to(root).as_posix() for f in dest.rglob('*') if f.is_file()]
    record(root,info,phase,names)
    raise ValueError('blocked before reconstruction or release: '+str(issues))

def capture(root,action,path,repair=None,engine='unspecified'):
    info=check(root);phase=info['phase']
    require(path.is_file(),'missing input asset')
    if action=='observe':
        require(phase=='observations','expected original intake')
        d=validate(read_object(path))
        save(root/'observed.json',d)
        for k in ('hero','sheet'):
            (root/(k+'.txt')).write_text(prompt(d,k),encoding='utf8')
        return record(root,info,'hero',['observed.json','hero.txt','sheet.txt'])
    require(phase!='observations','observe the original first')
    d=validate(read_object(root/'observed.json'))
    if action=='review':
        require(phase in ('review_hero','review_sheet','review_mesh'),'an asset is required')
        folder=info['pending']; stage=phase.split('_')[1]
        key=read(root/folder/'check.json')
        obs=read_object(path)
        reasons=check_review(d,obs,stage,review_key(root,key['files']))
        out=folder+'/result.json'
        save(root/out,dict(observation=obs,issues=reasons,accepted=not reasons))
        del info['pending']
        if reasons:
            print('rejected:',reasons)
            names=[out]
            if stage in ('hero','sheet'):
                (root/folder/'retry.txt').write_text(retry_prompt(d,stage,reasons))
                names.append(folder+'/retry.txt')
            return record(root,info,stage,names)
        info[stage]=folder
        return record(root,info,dict(hero='sheet',sheet='mesh',mesh='ready')[stage],[out])
    require(action==phase and phase in ('hero','sheet','mesh'),'respect the stage order')
    folder=phase+'-'+str(1+len(list(root.glob(phase+'-*'))))
    dest=root/folder
    dest.mkdir()
    if phase=='mesh':
        from fidelity import prepare
        require(path.suffix.lower() in ('.glb','.stl','.obj'), 'use a mesh file')
        out=dest/('raw'+path.suffix.lower())
        shutil.copyfile(path,out)
        if repair is not None:
            save(dest/'repair.json',repair)
            require(repair['output_sha256']==digest(out),'repair output changed')
            previous=read(root/repair['preserved']/'engine.json')
            require(previous['output_sha256']==repair['input_sha256'],'repair input changed')
            save(dest/'engine.json',dict(previous,repaired_sha256=digest(out)))
        else:
            save(dest/'engine.json',origin(root,info,path,engine))
        report=prepare(out,dest,d,root/info['sheet']/'views')
        if report['blocking']:reject(root,info,d,folder,report['blocking'])
    else:
        from PIL import Image
        from prep_and_split import generate_anatomy_qa,split_turnaround
        with Image.open(path) as img:
            require(img.format=='PNG','lossless PNG input required')
        out=dest/'image.png'
        shutil.copyfile(path,out)
        if phase=='hero':
            generate_anatomy_qa(out,dest/'anatomy.png',form=d['form'])
        else:
            from anatomy2d import sheet_audit
            try:
                split_turnaround(out,dest/'views')
                audit=sheet_audit(dest/'views',root/info['hero']/'image.png',d)
            except (ValueError,RuntimeError) as exc:
                reject(root,info,d,folder,[str(exc)])
            save(dest/'projection.json',audit)
            if audit['blocking']:reject(root,info,d,folder,audit['blocking'])
    names=[f.relative_to(root).as_posix() for f in dest.rglob('*') if f.is_file()]
    receipt=load_review(root,d,phase,names)
    save(dest/'check.json',receipt)
    print(json.dumps(receipt,ensure_ascii=False))
    info['pending']=folder
    return record(root,info,'review_'+phase,names+[folder+'/check.json'])

def cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path); p.add_argument('operation',choices=('observe','hero','sheet','mesh','review','recover','check'))
    p.add_argument('source',type=Path,nargs='?')
    p.add_argument('--engine',choices=('unspecified','local_mvl','other_local','hunyuan_web','other_external'),default='unspecified')
    a=p.parse_args()
    if a.operation=='check':print(json.dumps(check(a.root),indent=2))
    elif a.operation=='recover':
        from branch_repair import recover
        recover(a.root)
    else:
        require(a.source,'supply the observed JSON, review or asset')
        capture(a.root,a.operation,a.source,engine=a.engine)
if __name__=='__main__':
    try:cli()
    except (ValueError,KeyError,OSError,RuntimeError) as e:sys.exit('Intake stopped: '+str(e))
