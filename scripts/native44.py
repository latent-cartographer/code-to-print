"""Re-open and slice a clean editable A1 project from the selected geometry."""
from __future__ import annotations
import tempfile
from pathlib import Path
import trimesh as tm
from a1_project import write_project,inspect_native,native_slice,_arrange,load_plate
from assembly_geometry import require
from compare_kits import master_files
from revision_print import settings_for
from slice_check import save,read,digest
from route44 import selected

def groups(root):
    kit=selected(root)
    require(kit and kit.startswith('kits/'),'native project needs a checked kit')
    a=read(root/kit/'assembly.json')
    meshes={n:tm.load_mesh(root/kit/(n+'.stl')) for n in a['parts']}
    bed=a['build_volume_mm']
    try:
        _arrange(meshes,bed)
    except ValueError:
        # Retain the original print rotations, clearance, scale and build volume.
        result=[{k:v} for k,v in meshes.items()]
        for row in result:_arrange(row,bed)
        return result
    return [meshes]

def generate_native(root,studio,work):
    _,bed,prefs=master_files(root)
    require(list(bed)==[256]*3 and prefs['nozzle_mm']==.4 and prefs['material']=='PLA','native adapter requires A1 0.4 PLA')
    cfg,=(root/'master/slicer_presets').glob('*.json')
    settings,version,_=settings_for(root,None,studio,cfg,work)
    plates={}
    with tempfile.TemporaryDirectory(dir=root,prefix='.native-') as temp:
        dest=Path(temp)
        for i,models in enumerate(groups(root),1):
            key='plate_%02d'%i
            file=dest/('A1-v4.6-'+key+'.3mf')
            geom=write_project(file,models,settings,version,{},bed)
            evidence=native_slice(file,studio,cfg,work/key,dest/key,prefs['density_g_cm3'])
            require(evidence['source_sha256']==geom['sha256'],'native model changed during slicing')
            print('[native]',file.name,len(models),evidence['grams'],'g',evidence['seconds'],'s',flush=True)
            plates[key]=dict(geometry=geom,grams=evidence['grams'],seconds=evidence['seconds'],
                 toolpath_sha256=evidence['toolpath_sha256'],slice_sha256=digest(dest/key/'slice.json'))
        save(dest/'plates.json',plates)
        dest.rename(root/'native')

def verify_native(root):
    native=root/'native'
    plates=read(native/'plates.json')
    _,bed,prefs=master_files(root)
    batches=groups(root)
    workflow=read(root/'task.json').get('workflow')
    require(workflow in ('4.4','4.5','4.6'),'unknown native workflow')
    require(len(plates)==len(batches) and {p.name for p in native.glob('*.3mf')}==
        {p['geometry']['file'] for p in plates.values()},'wrong project inventory')
    for i,models in enumerate(batches,1):
        key='plate_%02d'%i
        record=plates[key]
        model=native/f'A1-v{workflow}-{key}.3mf'
        _,settings,_=load_plate(model)
        require(inspect_native(model,models,settings,{},bed)==record['geometry'],'native geometry changed')
        file=native/key/'slice.json'
        ev=read(file)
        require(ev['status']=='sliced' and not ev['outside'] and not ev['flags'] and
                ev['model_object_count']==ev['first_layer_model_count']==len(models) and
                set(ev['labels'])==set(models) and ev['preset_sha256']==prefs['process']['profile_sha256'] and
                float(ev['settings']['layer_height'])==prefs['process']['layer_height_mm'] and
                ev['source_sha256']==digest(model) and digest(file)==record['slice_sha256'] and
                (file.parent/'first_layer.png').is_file() and all(ev[k]==record[k] for k in ('grams','seconds','toolpath_sha256')),
                'incomplete native slice')
    return plates
