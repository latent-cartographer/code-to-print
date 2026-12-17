"""Cut an optional D-key sample directly from a v4.5 delivery, then re-slice on A1.

Usage: .venv/bin/python tools/spring_sample.py KIT --out-dir NEW --studio /path/to/BambuStudio
The two pieces are clipped, never re-created or turned. No printer connection.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import math
import shutil
import sys
import tempfile

import numpy as np
from scipy.spatial import cKDTree
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import a1_project as ap
from assembly_geometry import require, EPS, Solid, volume
from fit45 import _placement
from fit45_tab import _path, check_stl
from path45 import paint, audit
from path45_scan import _samples
from path_evidence import excavate, arrays
from revision_core import to_solid, to_mesh, validate_mesh, read, save, digest
from slice_check import scalar


def _joint(rig, fit, child=None):
    eligible=[q for q in fit['checks'] if q['kind']=='d_peg' and q['status']=='applied'
              and (child is None or child==q['child'])]
    require(eligible,'no matching, successfully fitted integral D spring')
    q=eligible[0]
    cut,=[c for c in rig['cuts'] if c['child']==q['child'] and c['parent']==q['parent']]
    j=cut['joints'][q['joint_index']]
    reverse=j.get('peg_on')=='child'
    peg,socket=(cut['child'],cut['parent']) if reverse else (cut['parent'],cut['child'])
    require(j['type']=='d_peg' and q['socket']==socket,'contact ownership changed')
    frames={name:_placement(rig,name,cut,j,reverse) for name in (peg,socket)}
    require(np.allclose(frames[socket],q['local_to_stl'],rtol=0.,atol=1.e-6),
            'socket frame differs from manufacturing record')
    require(np.allclose(frames[socket][:3,2],[0,0,1],atol=1.e-6) and
            frames[peg][2,2]>.60,'sample requires a bed-facing socket and upward key')
    # A plate containing a multi-hole part needs only the chosen interface here.
    local=dict(parts={n:rig['parts'][n] for n in frames},
               cuts=[dict(cut,joints=[j])],build_volume_mm=rig['build_volume_mm'])
    return local,dict(checks=[dict(q,joint_index=0)]),frames


def _crop(m,tf,q,is_peg,dz):
    """Keep stock around the working surfaces, preserving the original layer phase."""
    v=tf[:3,2]
    center=tf[:3,3]
    wall=q['wall_mm']
    reach=math.hypot(q['slot_back_mm'],q['slot_half_mm'])
    if is_peg:
        end=q['peg_depth_mm']
        center_xy=center[:2]+.5*end*v[:2]
        radius=reach+2.5*wall+.5*end*np.linalg.norm(v[:2])
        floor=center[2]-(4*wall+reach*np.linalg.norm(v[:2]))
        n=math.floor((floor-m.bounds[0,2])/dz)
        require(n>=1,'not enough stock beneath the angled pin')
        low=m.bounds[0,2]+n*dz
        high=center[2]+end*v[2]+reach*np.linalg.norm(v[:2])+wall
        guard_z=(-wall,end+.1*wall)
    else:
        require(abs(center[2]-m.bounds[0,2])<.00002,'socket mouth not on the first layer')
        center_xy=center[:2]
        radius=reach+2.5*wall
        low=m.bounds[0,2]-.1*wall
        high=center[2]+q['tab_length_mm']+3*wall
        guard_z=(-.1*wall,q['tab_length_mm']+wall)
    source=to_solid(m)
    cylinder=Solid.cylinder(high-low,radius,circular_segments=96).translate([*center_xy,low])
    keep=source^cylinder
    sample=check_stl(validate_mesh(to_mesh(keep),'clipped sample'))
    expected=low if is_peg else m.bounds[0,2]
    require(abs(sample.bounds[0,2]-expected)<1.e-6,'clipped part did not reach its intended bed plane')
    require(volume(keep)>EPS and volume(keep)<volume(source)-EPS,'nothing clipped')
    # Ensure every vertex in the operating region survives, plus a Boolean
    # volume check for faces crossing it with all their vertices outside.
    pts=np.einsum('ij,jk->ik',m.vertices-center,tf[:3,:3])
    inside=(np.linalg.norm(pts[:,:2],axis=1)<reach+wall)&(pts[:,2]>=guard_z[0])&(pts[:,2]<=guard_z[1])
    require(inside.sum()>10,'empty functional surface')
    deviation=float(cKDTree(sample.vertices).query(m.vertices[inside])[0].max())
    require(deviation<1.e-6,'an original joint feature moved')
    protected=Solid.cylinder(guard_z[1]-guard_z[0],reach+wall,circular_segments=96)
    protected=protected.translate([0,0,guard_z[0]]).transform(tf[:3])
    lost=volume((source^protected)-keep)
    require(lost<EPS,'joint material lost when clipping sample')
    phase=(sample.bounds[0,2]-m.bounds[0,2])/dz
    require(abs(phase-round(phase))<.0001,'layer phase changed')
    return sample,dict(unchanged_vertices=int(inside.sum()),max_vertex_shift_mm=deviation,
        protected_loss_mm3=lost,axis_stl=v.tolist(),stl_z_layers_removed=round(phase),layer_mm=dz)


def clip(rig,fit,models,heights,child=None):
    local,work,frames=_joint(rig,fit,child)
    q=work['checks'][0]
    peg,socket=frames
    pieces={}; records={}
    for name,tf in frames.items():
        pieces[name],records[name]=_crop(models[name],tf,q,name==peg,heights[name])
    return local,work,frames,pieces,records


def _binding(root,child):
    folder=root/'delivery'
    report=read(folder/'summary.json')
    fitpath=folder/'fit.json'
    assembly=folder/'parts/assembly.json'
    require(digest(fitpath)==report['fit_sha256'] and digest(assembly)==report['assembly_sha256'],
            'stale assembly or fit data')
    rig=read(assembly); fit=read(fitpath)
    require(rig['manufacturing']['fit_sha256']==digest(fitpath),'stale fit pointer')
    _,_,frames=_joint(rig,fit,child)
    sources={}; models={}; heights={}; settings=version=None
    for key,row in report['plates'].items():
        names=set(frames)&row['parts'].keys()
        if not names:continue
        filename=Path(row['file'])
        require(filename.name==row['file'] and filename.suffix=='.3mf','unexpected plate path')
        plate=folder/filename
        require(digest(plate)==row['sha256'],'delivered project changed')
        parts,cfg,ver=ap.load_plate(plate)
        if settings is None:settings,version=cfg,ver
        require(settings==cfg and version==ver,'inconsistent plate settings')
        for n in names:
            require(n not in sources and n==Path(n).name,'ambiguous part')
            source=folder/'parts'/(n+'.stl')
            require(digest(source)==report['files'][n]==rig['parts'][n]['sha256'],'stale part')
            value=parts[n]
            original=tm.load_mesh(source)
            mesh=value['mesh']
            require(np.array_equal(original.faces,mesh.faces) and
                    np.allclose(original.vertices,mesh.vertices,atol=1.e-7,rtol=0.),
                    'delivered geometry differs from registered part')
            models[n]=mesh
            heights[n]=float(value['options'].get('layer_height',cfg['layer_height']))
            sources[n]=dict(plate=filename.name,sha256=row['sha256'],stl_sha256=digest(source))
    require(sources.keys()==frames.keys(),'missing delivered socket or peg')
    return rig,fit,models,heights,settings,version,sources


def _peg_path(job,folder,row,label,frame,q,nozzle):
    """Estimate D flat and full insertion depth from bead envelopes in the real key frame."""
    folder.mkdir()
    excavate(job/'plate_1.gcode',folder,arc_error=nozzle/160)
    segments,labels=arrays(folder)
    use=segments[(labels==label)&(segments[:,7]==0)].astype(float)
    xy,r,idx=_samples(use,nozzle/16)
    h=use[idx,5]/2
    xyz=np.c_[xy,use[idx,4]-h]
    local=np.einsum('ij,jk->ik',xyz-frame[:3,3]-row['translation'],frame[:3,:3])
    x,y,z=local.T
    # Actual tilted shaft, modelled as a swept horizontal bead with finite height.
    envelope=lambda i:r*np.linalg.norm(frame[:2,i])+h*abs(frame[2,i])
    active=(z>nozzle)&(z<q['peg_depth_mm']-nozzle)&(abs(y)<q['tab_half_mm'])
    require(active.any(),'no deposited D-flat surface')
    top=float(np.max(z+envelope(2)))
    flat=float(np.max((x+envelope(0))[active]))
    require(abs(top-q['peg_depth_mm'])<nozzle and abs(flat-q['peg_flat_mm'])<nozzle/2,
            'deposited D peg differs from expected dimensions')
    return dict(estimated_depth_mm=round(top,4),estimated_flat_x_mm=round(flat,4),
                nominal_depth_mm=q['peg_depth_mm'],nominal_flat_x_mm=q['peg_flat_mm'])


def _generate(root,dest,tmp,studio,child):
    rig,fit,models,heights,cfg,version,sources=_binding(root,child)
    local,work,frames,pieces,records=clip(rig,fit,models,heights,child)
    peg,socket=frames
    q=work['checks'][0]
    bed=local['build_volume_mm']
    offsets=(pieces[peg].extents[0]+pieces[socket].extents[0])/4+9.
    layout={peg:(bed[0]/2-offsets,bed[1]/2),socket:(bed[0]/2+offsets,bed[1]/2)}
    overrides={k:str(v) for k,v in heights.items() if v!=float(cfg['layer_height'])}
    project=dest/'A1-D-spring-sample.3mf'
    ap.write_project(project,pieces,cfg,version,overrides,bed,layout)
    marks=paint(project,local,pieces,work)
    require(not marks['flags'],'sample support mask needs review')
    inventory=ap.inspect_native(project,pieces,cfg,overrides,bed)
    rows=ap.load_plate(project)[0]
    actual={n:to_solid(rows[n]['mesh']).transform(np.linalg.inv(tf)[:3]) for n,tf in frames.items()}
    pressure=_path(actual[socket],actual[peg],q,fit['nozzle_mm'])
    template,=(root/'master/slicer_presets').glob('*.json')
    density=float(scalar(cfg['filament_density']))
    job=tmp/'slice'
    ev=ap.native_slice(project,studio,template,job,dest/'audit',density)
    path=audit(project,job,local,pieces,work)
    require(path['status']=='passed' and not path['flags'] and
            path['gcode_sha256']==ev['toolpath_sha256'] and
            path['project_sha256']==ev['source_sha256']==inventory['sha256'] and
            len(path['targets'])==1,'slice did not preserve D spring: '+str(path['flags']))
    spring=path['targets'][0]['spring']
    male=_peg_path(job,tmp/'tip',rows[peg],ev['labels'][peg],frames[peg],q,fit['nozzle_mm'])
    pressure_estimate=male['estimated_flat_x_mm']-spring['cam_x_mm']
    require(pressure_estimate>0,'deposited geometry does not reach the spring')
    report=dict(source=sources,orientation='original axes, XY placement only and integer layer shift',
        geometry=records,from_left=[peg,socket],fit=q,inventory=inventory,paths=path,
        key_path=male,estimated_center_overlap_mm=round(pressure_estimate,4),
        insertion=pressure,grams=ev['grams'],seconds=ev['seconds'],warnings=ev['warnings'],
        physical_verified=False,scope='Local printed fits only. Cooling, adhesion, material and external loads can differ.')
    save(dest/'audit/paint.json',marks)
    save(dest/'audit/report.json',report)
    shutil.copyfile(job/'check.3mf',dest/'audit/slice-evidence.zip')
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('kit',type=Path)
    p.add_argument('--out-dir',type=Path,required=True)
    p.add_argument('--studio',type=Path,required=True)
    p.add_argument('--child',help='assembly child name; default is the first eligible D spring')
    a=p.parse_args()
    target=a.out_dir.resolve()
    require(not target.exists(),'choose an unused output directory')
    target.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=target.parent,prefix='.spring-') as t:
        tmp=Path(t); dest=tmp/'result'; dest.mkdir()
        report=_generate(a.kit.resolve(),dest,tmp,a.studio.resolve(),a.child)
        dest.rename(target)
    print(target/report['inventory']['file'],report['grams'],'g',report['seconds'],'s')


if __name__=='__main__':
    main()
