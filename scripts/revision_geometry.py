"""Generate seam alternatives from the uncut stock, with no decorative filler."""
from __future__ import annotations

from copy import deepcopy
from functools import partial
import math
from pathlib import Path
import shutil

import manifold3d as md
import numpy as np
from scipy.optimize import minimize
import trimesh as tm

from articulated_ball import _cylinder, _lathe, make_ball
from articulated_build import moving_cut
from articulated_swivel import make_swivel
from assembly_geometry import Assembly, Solid, EPS, check_part, frame, require, volume
from revision_core import (digest, joints, local_frame, read, save, to_mesh, to_solid,
                           validate_mesh)


def _revolve(points):
    return md.CrossSection([np.asarray(points)],md.FillRule.EvenOdd).revolve(128)


def _arc(r,lo,hi,n):
    return [(math.sqrt(r*r-z*z),z) for z in np.linspace(lo,hi,n)]


def spherical(parent,child,pose,options,*,whole,profile,gap):
    """Transfer a sector of the *original* body to the mobile cap. Keep the post separate."""
    _,old,info=make_ball(parent,child,pose,options)
    R=profile['outer_mm']
    r=info['diameter_mm']/2
    bore=info['socket_diameter_mm']/2
    mouth=info['mouth_diameter_mm']/2
    h=info['center_offset_mm']
    sleeve=bore+max(1.2,info['min_wall_mm'])
    outer=sleeve+.65
    # Keep the slot and flex ring clear. Calibrated ID allowances are size-dependent.
    inner=max(outer+.09, outer+.13-.16*(r-2.75))
    post=max(2.35,info['stem_diameter_mm']/2+.7)
    require(R>inner+1. and R<=r*4.6, 'spherical cut outside local stock')
    ctr=pose.copy()
    ctr[:3,3]=info['center_mm']
    def world(s):return s.transform(ctr[:3])
    low=-min(R*.641,8.)
    require(math.sqrt(R**2-low**2)>inner+.23 and low< -h-.5,'sector too shallow')
    sector=_revolve([(inner,low+.23),(inner+.23,low)]+_arc(R,low,-.28,56)+[(inner,-.28)])
    flare=_revolve([(.01,low-.4),(post+.21+.462*abs(low-.4),low-.4),
                    (post+.21,-.01),(.01,-.01)])
    sector=sector-flare
    sr=R+gap
    bottom=-math.sqrt(sr**2-post**2)
    trim=_revolve([(post,bottom)]+_arc(sr,bottom,-.25,68)[1:]+
                  [(1.25,-.25),(1.25,-3.49),(post,-3.9)])
    # Re-intersect to avoid a coplanar union across the original section.
    local=whole.transform(np.linalg.inv(ctr)[:3])
    lo,hi=np.array(local.bounding_box()).reshape(2,3)
    half=Solid.cube((hi[0]-lo[0]+2,hi[1]-lo[1]+2,hi[2]+h+1)).translate(
        (lo[0]-1,lo[1]-1,-h))
    pieces=(whole^world(half+sector)).decompose()
    marker=Solid.sphere(.4,12).translate(info['center_mm'])
    caps=[p for p in pieces if volume(p^marker)>EPS]
    require(len(caps)==1,'uncertain sector ownership')
    raw=caps[0]
    recovered=volume(parent^world(sector))
    require(recovered>EPS and abs(volume(raw)-volume(child)-recovered)<.001,
            'sector crosses an unrelated contour or leaves disconnected fragments')
    bevel=.30
    root=h+.85*bore
    polar=np.linspace(math.acos((bevel-h)/bore),0.,48)
    bowl=_lathe([(0,-.1),(mouth+bevel+.1,-.1)]+[(bore*math.sin(a),h+bore*math.cos(a))for a in polar])
    moat=_cylinder(outer,-.1,root)-_cylinder(sleeve,-.2,root+.1)
    slot=Solid.cube((2*sleeve+.65,info['slot_width_mm'],root+.1),center=True).translate((0,0,(root-.1)/2))
    cap=raw-(bowl+moat+slot+slot.rotate((0,0,90))).transform(pose[:3])
    require(abs(volume(cap)-volume(old)-recovered)<.002,'unintended socket change')
    stud=_cylinder(info['stem_diameter_mm']/2,-4.,h)+Solid.sphere(r,96).translate((0,0,h))
    base=(parent-world(trim))+stud.transform(pose[:3])
    check_part(cap,'spherical cap')
    check_part(base,'spherical pocket')
    require(volume(base^cap)<=EPS,'spherical overlap at rest')
    # The upstream test was for the plain cut. The final release retests these exported solids.
    info.update(seam=dict(**profile,external_gap_mm=gap,transferred_mm3=recovered),
                relief_radius_mm=sr, insertion={'status':'requires_final_mesh_check'})
    return base,cap,info


def validate_displacement(mesh,changed,pick):
    require(np.array_equal(mesh.faces,changed.faces) and
            np.array_equal(mesh.vertices[~pick],changed.vertices[~pick]),
            'land deformation outside selected vertices')
    moved=pick[mesh.faces].any(axis=1)
    require(moved.any() and np.min(np.sum(changed.face_normals[moved]*mesh.face_normals[moved],axis=1))>.70 and
            changed.volume>mesh.volume,'invalid contact lands')


def apply_lands(mesh,cut,transform,gap):
    """Four smooth lands only on the existing spherical bore in joint coordinates."""
    j=cut['joints'][0]
    r=j['diameter_mm']/2
    local=transform@local_frame(cut)
    p=np.einsum("ij,jk->ik",mesh.vertices-local[:3,3],local[:3,:3])
    bore=j['socket_diameter_mm']/2
    require(0<=gap<bore-r,'lands must be within the socket')
    def fade(x,l,u):
        a=np.clip((np.abs(x)-l)/(u-l),0,1)
        return 1-a*a*(3-2*a)
    phi=np.degrees(np.arctan2(p[:,1],p[:,0]))%90-45
    z=p[:,2]
    w=fade(phi,11.3,26.2)*fade(z,.46,.95)*(np.abs(np.linalg.norm(p,axis=1)-bore)<8e-5)
    pick=w>1e-7
    require(pick.sum()>150,'not enough bore vertices for friction lands')
    radius=np.linalg.norm(p[pick,:2],axis=1)
    scale=(np.sqrt((r+gap)**2-z[pick]**2)/radius-1)*w[pick]
    changed=mesh.copy()
    changed.vertices[pick]+= np.einsum("ij,kj->ik",p[pick,:2]*scale[:,None],local[:3,:2])
    # A remote unmodified triangle can have a zero unit normal in trimesh
    # at machine precision. Only triangles incident to moved vertices can
    # invert. All triangles still pass the solid and exported STL checks.
    validate_displacement(mesh,changed,pick)
    j.update(land_gap_mm=gap,land_vertices=int(pick.sum()),
             holding_method='integral four-land bore, measure before adding a shim',
             hardware='',assembly_note='清理槽口和支撑，保留四瓣内侧触点。原样试装并测保持力。')
    for key in ('shim_thickness_mm','shim_preload_mm'):
        j.pop(key,None)
    return validate_mesh(changed,cut['child'])


class JointBuildFailure(ValueError):
    """Tag the failing interface without inferring it from a translated message."""

    def __init__(self, child, cause):
        self.child = child
        super().__init__(f"{child}: {cause}")


def rebuild(source,plan,cfg,profile):
    """Replay the plan from stock. Preserve the original local coordinate axes."""
    a=Assembly({'body':to_solid(tm.load_mesh(source))})
    cuts=deepcopy(plan['cuts'])
    for c in cuts:
        name=c['child']
        fn=None
        if name in profile:
            row=profile[name]
            shift=frame(c)@row['shift_mm']
            c['origin_mm']=(np.asarray(c['origin_mm'])+shift).tolist()
            if 'outer_mm' in row:
                fn=partial(spherical,whole=a.parts[c['parent']],profile=row,gap=cfg['external_gap_mm'])
        if name in cfg.get('swivels',{}):
            fn=partial(make_swivel,crown=cfg['swivels'][name])
        try:
            if c['joints'][0]['type'] in ('ball','swivel','hinge'):
                moving_cut(a,c,plan['min_wall_mm'],builder=fn)
            else:
                a.split(c,plan['min_wall_mm'])
        except ValueError as exc:
            raise JointBuildFailure(name,exc) from exc
    return a


def make_scene(kit,source,cfg,profile,out,*,sweep_cache=None):
    """Export re-aligned float32 STL, then use read-back meshes for all downstream checks."""
    data=read(kit/'assembly.json')
    plan=read(kit/'plan.json')
    require(data['source_sha256']==plan['source_sha256']==digest(source),'stale base kit')
    cuts=joints(data)
    require({c for c,k in cuts.items() if k['joints'][0]['type']=='ball'}==set(cfg['ball_joints']),
            'ball list differs from reference')
    require(all(c in cuts and cuts[c]['joints'][0]['type']=='swivel' for c in cfg.get('swivels',{})),
            'swivel list differs from reference')
    require(all(c['joints'][0]['type']!='hinge' for c in cuts.values()),
            'hardware envelope needs separate revision review')
    a=rebuild(source,plan,cfg,profile)
    require(a.parts.keys()==data['parts'].keys(),'part inventory changed')
    data['cuts']=a.cuts
    if any(row.get('clearance_side') for row in profile.values()):
        from clearance_relief import apply
        data['clearance_relief']=apply(a,data,cfg,profile,sweep_cache)
    cuts=joints(data)
    affected=set(cfg['ball_joints'])|{cuts[n]['parent'] for n in cfg.get('swivels',{})}
    affected|={cuts[n]['parent'] for n in profile}
    out.mkdir(parents=True,exist_ok=False)
    for n,item in data['parts'].items():
        path=out/(n+'.stl')
        t=np.array(item['model_to_stl'])
        if n not in affected:
            shutil.copyfile(kit/path.name,path)
            original=tm.load_mesh(path)
            require(abs(original.volume-volume(a.parts[n]))<max(.01,original.volume*2e-5),
                    f'{n}: unexpected upstream change')
        else:
            mesh=to_mesh(a.parts[n].transform(t[:3]))
            spec=cfg['ball_joints'].get(n,{})
            if 'land_gap_mm' in spec:
                try:
                    mesh=apply_lands(mesh,cuts[n],t,spec['land_gap_mm'])
                except ValueError as exc:
                    raise JointBuildFailure(n,exc) from exc
                j=cuts[n]['joints'][0]
                j['contact_profile']=spec
                j['insertion']=cuts[n]['insertion']={'status':'requires_final_mesh_check'}
            adjust=-mesh.bounds.mean(axis=0)
            adjust[2]=-mesh.bounds[0,2]
            mesh.apply_translation(adjust)
            t[:3,3]+=adjust
            mesh.export(path)
            actual=tm.load_mesh(path)
            if np.any(actual.area_faces<=0):
                actual.update_faces(actual.area_faces>0)
                actual.remove_unreferenced_vertices()
                actual.export(path)
            actual=validate_mesh(tm.load_mesh(path),n)
            require(abs(actual.volume-mesh.volume)<max(.001,mesh.volume*2e-5),f'{n}: lost STL volume')
        mesh=validate_mesh(tm.load_mesh(path),n)
        require(abs(mesh.bounds[0,2])<.00005,'bad grounding')
        item.clear()
        item.update(model_to_stl=t.tolist(),size_mm=mesh.extents.tolist(),triangles=len(mesh.faces),
                    watertight=True,volume_mm3=mesh.volume,sha256=digest(path))
    data['revision']=dict(seams=profile,external_gap_mm=cfg['external_gap_mm'])
    for key in ('motion_report','reassembly','checks'):
        data.pop(key,None)
    save(out/'assembly.json',data)
    return data


def _patch(stock,z):
    seed=md.CrossSection.circle(.05,12)
    rings=[p for p in stock.slice(float(z)).decompose() if (p^seed).area()>0]
    require(len(rings)==1,'no single closed section around the pivot')
    outer=max(rings[0].to_polygons(),key=lambda x:np.abs(np.sum(x[:,0]*np.roll(x[:,1],-1)-x[:,1]*np.roll(x[:,0],-1))))
    return np.asarray(outer),rings[0]


def _contour(stock,j,limit):
    """Find an inset section with a strong concave contour. Constrain the bore and surrounding wall."""
    r=j['diameter_mm']/2
    h=j['center_offset_mm']
    bore=j['socket_diameter_mm']/2
    reach=bore+max(1.2,j['min_wall_mm'])+.65+j['min_wall_mm']
    step=min(.35,max(.10,limit/5))
    scores=[]
    for dz in np.arange(-min(.9,limit),min(.9,limit)+1e-6,step):
        try:
            heights=[dz-h+s for s in (-step,0,step)]
            rings=[_patch(stock,z) for z in heights]
            pts,rim=rings[1]
            # Deep samples constrain room around the four petals.
            wall=np.vstack([_patch(stock,z)[0] for z in np.linspace(dz-h,dz+bore+j['min_wall_mm'],22)])
            max_move=math.sqrt(max(0,limit**2-dz**2))
            def loss(x):
                radii=np.linalg.norm(pts-x,axis=1)
                return float(radii.max()+.03*np.linalg.norm(x))
            constraints=[dict(type='ineq',fun=lambda x:np.min(np.linalg.norm(wall-x,axis=1))-reach),
                         dict(type='ineq',fun=lambda x:max_move-np.linalg.norm(x))]
            plan=minimize(loss,[0.,0.],method='SLSQP',constraints=constraints,options={'maxiter':55})
            if not plan.success: continue
            x=plan.x
            perimeters=[np.linalg.norm(p-np.roll(p,1,axis=0),axis=1).sum() for p,_ in rings]
            crease=(perimeters[0]+perimeters[2])/2-perimeters[1]
            shift=np.round([*x,dz],4)
            if np.linalg.norm(shift)>limit:
                shift*=max(0,(limit-.0002)/np.linalg.norm(shift))
            radius=math.hypot(np.linalg.norm(pts-x,axis=1).max(),h)
            cost=loss(x)+.1*abs(dz)-.40*crease
            scores.append((cost,dict(outer_mm=round(radius+.12,3),shift_mm=shift.tolist())))
        except ValueError:
            continue
    require(scores, 'no acceptable section for a contour-guided cut')
    return min(scores,key=lambda x:x[0])[1]


def _inset(stock,j,limit,outline):
    """Reach underneath strongly asymmetric areas. Otherwise retain the cut plane."""
    r=j['diameter_mm']/2
    h=j['center_offset_mm']
    norms=np.linalg.norm(outline,axis=1)
    dz=-min(.20*r,.4*limit) if norms.max()>1.5*norms.min() else 0.
    cloud=_patch(stock,dz-h)[0]
    depth=j['depth_mm']+j['min_wall_mm']
    wall=np.vstack([_patch(stock,dz-h+t)[0]for t in np.linspace(0,depth,22)])
    reach=j['socket_diameter_mm']/2+max(1.2,j['min_wall_mm'])+.65+j['min_wall_mm']+.01
    size=lambda x:np.linalg.norm(cloud-x,axis=1).max()
    room=math.sqrt(max(limit**2-dz**2,0))
    bound=min(.95*limit,room-.0001)
    a=minimize(size,[0.,0.],method='SLSQP',
               constraints=[dict(type='ineq',fun=lambda x:np.min(np.linalg.norm(wall-x,axis=1))-reach),
                            dict(type='ineq',fun=lambda x:bound-np.linalg.norm(x))])
    require(a.success and np.linalg.norm(a.x)<=room,'no alternative inset')
    return dict(shift_mm=[*np.round(a.x,4).tolist(),float(dz)],outer_mm=round(math.hypot(size(a.x),h)+.12,3))


def propose(master,data,cfg):
    """Generate real alternatives from geometry even with no earlier manual trial."""
    solid=to_solid(master)
    center,contour,inset={},{},{}
    failed={}
    for n,c in joints(data).items():
        if n not in cfg['ball_joints']:continue
        local=solid.transform(np.linalg.inv(local_frame(c))[:3])
        j=c['joints'][0]
        h=j['center_offset_mm']
        try:
            pts,_=_patch(local,-h)
            outer=math.hypot(np.linalg.norm(pts,axis=1).max(),h)
            center[n]=dict(outer_mm=round(outer+.12,3),shift_mm=[0,0,0])
            for title,store,choose in [('contour',contour,lambda:_contour(local,j,cfg['max_shift_mm'])),
                                       ('inset',inset,lambda:_inset(local,j,cfg['max_shift_mm'],pts))]:
                try: store[n]=choose()
                except ValueError as e: failed[n+'/'+title]=str(e)
        except ValueError as e:
            failed[n]=str(e)
    result={'flat':{}}
    if center: result['spherical']=center
    if contour: result['contour']=contour
    if inset: result['inset']=inset
    if cfg.get('previous_trial'):result['trial']=cfg['previous_trial']
    return result,failed
