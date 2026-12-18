"""Assemble the delivered solids in their actual frames. Never infer a pass from a part name."""
from __future__ import annotations
import itertools
from pathlib import Path
import numpy as np
from assembly_geometry import EPS, require, volume, frame, Solid
from revision_core import to_solid, joints, local_frame, identity, validate_mesh, read, digest
from revision_motion import Screen, entry_paths, pose_evidence, test_grid, deviation
from master_qc import clipped_feet, sweep, floor_check, readback_floor


def restored(items, rig):
    return {n:validate_mesh(items[n].copy(),n).apply_transform(np.linalg.inv(row['model_to_stl']))
            for n,row in rig['parts'].items()}


def agree(a,b):
    return bool(a.vertices.shape==b.vertices.shape and np.array_equal(a.faces,b.faces)
                and np.max(abs(a.vertices-b.vertices))<1.e-7)


def match_parts(reference,actual):
    require(set(reference)==set(actual),'delivery inventory changed')
    for n,m in reference.items():
        require(agree(m,actual[n]),f'{n}: the delivered part no longer matches the optimized solid')


def _hits(triangles, xy):
    # Triangle projection along the local axis. Avoid dependency on rtree.
    lo=triangles[:,:,:2].min(1)
    hi=triangles[:,:,:2].max(1)
    out=[]
    for x,y in xy:
        tri=triangles[(lo[:,0]<=x)&(lo[:,1]<=y)&(hi[:,0]>=x)&(hi[:,1]>=y)]-[x,y,0]
        a=tri[:,0]; u=tri[:,1]-a; v=tri[:,2]-a
        den=u[:,0]*v[:,1]-u[:,1]*v[:,0]
        den[abs(den)<1e-12]=np.nan
        p=(a[:,1]*v[:,0]-a[:,0]*v[:,1])/den
        q=(a[:,0]*u[:,1]-a[:,1]*u[:,0])/den
        ok=(p>=-1e-7)&(q>=-1e-7)&(p+q<1+1e-7)
        out.append((a[:,2]+p*u[:,2]+q*v[:,2])[ok])
    return out


def seam_trace(scene,cut):
    """Measure where the approved recut lies. The ring scales with the swept envelope."""
    joint=cut['joints'][0]
    outer=joint['seam']['outer_mm']
    bore=joint['socket_diameter_mm']/2
    radius=(outer*2+bore)/3
    theta=np.arange(24)*np.pi/12
    xy=np.column_stack((np.cos(theta),np.sin(theta)))*radius
    f=np.linalg.inv(local_frame(cut))
    samples=[]
    for n in (cut['child'],cut['parent']):
        m=scene[n].copy().apply_transform(f)
        tri=m.triangles
        # Far surfaces on the same limb must not be counted as the joint.
        use=(tri[:,:,2].min(1)<outer*1.25)&(tri[:,:,2].max(1)>-outer*1.25)
        samples.append(_hits(tri[use],xy))
    def val(row,fn):
        a=row[abs(row)<outer*1.25]
        return float(fn(a)) if len(a) else None
    result=[]
    for ca,pa in zip(*samples):
        u=val(ca,min); v=val(pa,max)
        result.append(None if u is None or v is None else round(u-v,5))
    return dict(radius_mm=round(radius,5),step_deg=15,axial_mm=result,
                paired_rays=sum(x is not None for x in result))


def compare_trace(ref,candidate,tolerance):
    def ok(x,y):
        if x is None or y is None:return x is y
        return abs(x-y)<=tolerance
    return (bool(ref['paired_rays']) and len(ref['axial_mm'])==len(candidate['axial_mm'])
            and all(ok(x,y) for x,y in zip(ref['axial_mm'],candidate['axial_mm'])))


def seam_guard(original,final,rig,nozzle,previous=None):
    records={}
    for key,cut in joints(rig).items():
        j=cut['joints'][0]
        if j['type']!='ball' or 'seam' not in j:continue
        expected=seam_trace(original,cut)
        now=seam_trace(final,cut)
        tol=nozzle/20
        require(compare_trace(expected,now,tol),f'{key}: recut missing or seam changed during export')
        row=dict(parent=cut['parent'],child=key,reference=expected,readback=now,max_change_mm=tol)
        if previous is not None:
            # Check both directions of accidental old/new substitution in the new joint frame.
            row['substitutions']=[]
            for keys in [(key,),(cut['parent'],),(key,cut['parent'])]:
                mix=dict(final)
                for n in keys:mix[n]=previous[n]
                sample=seam_trace(mix,cut)
                wrong=any(not agree(final[n],mix[n]) for n in keys)
                row['substitutions'].append(dict(replaced=list(keys),trace=sample,
                    trace_matches=compare_trace(expected,sample,tol),rejected_by_shape=wrong))
        records[key]=row
    return records


def base_guard(root,scene,base,*,v46=False):
    if base is None:return dict(status='not_applicable')
    cfg=read(root/'master/effective_spec.json')['display_base']
    depth=cfg['foot_socket_depth_mm']
    floor=cfg['height_mm']-depth
    if v46 or read(root/'task.json').get('workflow')=='4.6':
        floor=readback_floor(base,floor)
    deck=to_solid(base)
    paths={}
    for n,m in scene.items():
        if m.bounds[0,2]>depth+.5:continue
        foot=clipped_feet(to_solid(m),depth)
        paths[n]=sweep(foot,deck,floor,depth)
        require(not paths[n]['hits'],f'{n}: assembled part collides with base')
        floor_check(foot,deck,floor,depth,cfg['foot_socket_clearance_xy_mm'])
    require(paths,'no assembled feet at socket height')
    return dict(status='passed',seat_z_mm=floor,parts=paths)


def spring_masks(data,fit):
    byname={c['child']:c for c in data['cuts']}
    result={}
    for r in fit['checks']:
        if r['kind']!='d_peg' or r['status']!='applied':continue
        cut=byname[r['child']]
        index=r['joint_index']
        lands=result.setdefault(r['child'],{})
        require(type(index) is int and 0<=index<len(cut['joints']) and index not in lands,
                'invalid or duplicate elastic joint index')
        joint=cut['joints'][index]
        moving=joint.get('peg_on','parent')=='parent'
        require(joint['type']=='d_peg' and cut['parent']==r['parent'] and
                r['socket']==cut['child' if moving else 'parent'],'invalid elastic joint owner')
        low,high=np.array(r['cam_bounds_mm'],float)
        require(np.all(high>low) and np.isfinite([low,high]).all(),'invalid elastic contact box')
        f=np.linalg.inv(data['parts'][r['socket']]['model_to_stl'])@np.array(r['local_to_stl'])
        expected=np.eye(4)
        expected[:3,:3]=frame(cut)
        if not moving:expected[:3,1:3]*=-1
        expected[:3,3]=joint['center_mm']
        require(np.allclose(f,expected,rtol=0,atol=1e-6),'misregistered elastic contact box')
        s=Solid.cube(high-low).translate(low).transform(f[:3])
        require(all(volume(s^old)<=EPS for old,_ in lands.values()),'overlapping elastic contact boxes')
        lands[index]=(s,moving)
    return result


def rest_checks(solids,data,masks,compliant=()):
    """Only pairs at the actual compressible land may have an intentional overlap."""
    cuts={frozenset((c['parent'],c['child'])):c for c in data['cuts']}
    pins={j['pin']:(c,j) for c in data['cuts'] for j in c['joints'] if 'pin' in j}
    rows=[]
    for a,b in itertools.combinations(solids,2):
        cut=cuts.get(frozenset((a,b)))
        hit=solids[a]^solids[b]
        raw=left=volume(hit); kind='clear'
        diff=hit
        preload=[]
        if cut and cut['child'] in masks:
            kind='elastic_land'
            for index,(mask,_) in sorted(masks[cut['child']].items()):
                contact=volume(hit^mask)
                require(contact>EPS,f"{cut['child']} joint {index}: no elastic preload")
                preload.append(dict(joint_index=index,overlap_mm3=round(contact,7)))
                diff=diff-mask
            left=volume(diff)
        elif cut and cut['joints'][0]['type']=='ball':
            left=deviation(hit,cut['joints'][0])
            if raw>EPS:kind='ball_contact_band'
        elif a in compliant or b in compliant:
            pin,owner=(a,b) if a in compliant else (b,a)
            c,j=pins[pin]
            if owner in (c['parent'],c['child']):
                pts=np.array(hit.to_mesh64().vert_properties)[:,:3]
                if len(pts):
                    xyz=np.einsum('ij,jk->ik',pts-j['center_mm'],frame(c))
                    # Bound both the compression and the axial volume in the actual bore.
                    margin=j['radial_clearance_mm']
                    require(abs(xyz[:,2]).max()<=j['socket_depth_mm']+1e-4 and
                            np.linalg.norm(xyz[:,:2],axis=1).max()<=j['socket_diameter_mm']/2+margin/2+1e-4,
                            f'{pin}: interference exceeds the bore')
                    kind='compliant_pin'
                    left=0.
        if left>EPS and cut and cut['joints'][0]['type'] not in ('ball','swivel','hinge'):
            pts=np.asarray(diff.to_mesh64().vert_properties)[:,:3]
            if len(pts) and np.max(abs(np.einsum('ij,j->i',pts-cut['origin_mm'],cut['normal'])))<1e-5:
                left=0.
                if kind=='clear':kind='float32_plane'
        require(left<=EPS,f'unexpected collision {a}/{b}: {left:g} mm3')
        rows.append(dict(pair=[a,b],mode=kind,overlap_mm3=round(raw,7),unintended_mm3=round(left,7)))
        if len(preload)>1:rows[-1]['elastic_lands']=preload
    return rows


def motion_guard(root,rig,models,fit,pose,prefs,*,v46=False):
    scene=restored(models,rig)
    masks=spring_masks(rig,fit)
    solids={n:to_solid(m) for n,m in scene.items()}
    groups={k:v for k,v in fit.get('pin_groups',{}).items() if v} or {'A':{}}
    static={}
    for key,pins in groups.items():
        parts=dict(solids)
        for n,v in pins.items():
            parts[n]=to_solid(models[v].copy().apply_transform(np.linalg.inv(rig['parts'][n]['model_to_stl'])))
        static[key]=rest_checks(parts,rig,masks,pins if key=='C' else ())
    report=dict(static=static,physical_verified=False)
    if v46:
        from motion46 import diagnose, no_path, trajectory
        report['trajectory']=no_path('no movable joint')
    if not rig['cuts']:return report
    if any(j['type']=='hinge' for c in rig['cuts'] for j in c['joints']):
        report['review']='hardware envelope requires separate analysis'
        if v46:report['trajectory']=no_path(report['review'],review=True)
        return report
    s=Screen(scene,rig)
    report['entry']=entry_paths(s,contact_masks=masks)
    if not joints(rig):return report
    if v46 and not pose.get('angles_deg'):
        report['review']='missing target angles'
        report['trajectory']=no_path(report['review'],review=True)
        return report
    target=pose['angles_deg']
    check=pose_evidence(s,target,1.,prefs)
    report['target']=dict(samples=check['samples'],angles_deg=target,checks=check['checks'],load=check['load'])
    if v46:
        path=trajectory(s,target,prefs['nozzle_mm'])
        report['trajectory']=path
        if path['status']=='review':report['review']=path['reason']

    def audit_grid(angles,groups,baseline):
        hits={} if v46 else None
        bad,rec=test_grid(s,angles,groups,baseline,complete=True,first_hits=hits)
        if v46:rec.update(diagnose(s,angles,groups,bad,hits,prefs['nozzle_mm']))
        return bad,rec

    report['motion']={}
    cfg=read(root/'task.json').get('revision')
    if cfg:
        from pose_challenge import suites
        for suite in suites(root/'revision',rig,cfg):
            with np.load(suite.path,allow_pickle=False) as archive:
                baseline=archive['chosen_blocked']
                require(all(np.array_equal(a,archive[k]) for k,a in suite.angles.items()),'pose angles changed')
            bad,rec=audit_grid(suite.angles,suite.groups,baseline)
            require(rec['lost']==0,'pre-fit motion lost after optimization')
            rec['baseline_sha256']=digest(suite.path)
            rec['mask_sha256']=identity(bad.tolist())
            report['motion'][suite.key]=rec
    else:
        from pose_challenge import challenge
        from revision_core import read_scene
        from route44 import selected
        angles,groups=challenge(rig,dict(ball_joints=[n for n,c in joints(rig).items()
                                  if c['joints'][0]['type']=='ball'],tilt_deg=[20]))
        baseline=Screen(read_scene(root/selected(root),rig),rig)
        pre,_=test_grid(baseline,angles,groups)
        _,rec=audit_grid(angles,groups,pre)
        require(rec['lost']==0 and rec['retained']>0,'pose regression on selected assembly')
        report['motion']['challenge']=rec
    return report
