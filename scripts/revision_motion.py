"""Compare complete sets of feasible poses in joint-local coordinates.

Surface BVH is a filter. Positive cases use solid intersections. All relative
transforms are recomputed with each assembly's own pivot positions.
"""
from __future__ import annotations
import itertools
import math
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation
import trimesh as tm

from assembly_geometry import EPS, frame, require, volume
from articulated_motion import LIMITS, descendants
from revision_core import backend, identity, joints, local_frame, read_scene, to_solid, transforms


class Tree:
    def __init__(self,tri):
        t=np.ascontiguousarray(tri,dtype=np.float64)
        require(t.ndim==3 and t.shape[1:]==(3,3) and len(t)>0 and np.isfinite(t).all(),'bad BVH input')
        self.lib=backend()
        self.h=self.lib.make_mesh(t.ctypes.data,len(t))

    def __del__(self):
        if getattr(self,'h',None):
            self.lib.drop(self.h)

    def intersect(self,other,T):
        rows,idx=np.unique(T.reshape(len(T),16).round(11),axis=0,return_inverse=True)
        M=rows.reshape(-1,4,4)
        buf=np.ascontiguousarray(np.c_[M[:,:3,:3].reshape(-1,9),M[:,:3,3]],dtype=np.float64)
        require(np.isfinite(buf).all(),'motion contains invalid values')
        out=np.zeros(len(buf),np.uint8)
        self.lib.batch(self.h,other.h,buf.ctypes.data,len(buf),out.ctypes.data,5)
        return out[idx.ravel()].astype(bool)


def pose_grid(data,cfg):
    pivots=joints(data)
    balls=[n for n,c in pivots.items() if c['joints'][0]['type']=='ball']
    require(set(balls)==set(cfg['ball_joints']),'pose grid ball mismatch')
    twists=range(-90,91,cfg['twist_step_deg'])
    fan=np.array([(az,tilt,twist)for az in range(0,360,cfg['bearing_step_deg'])
                  for twist in twists for tilt in cfg['tilt_deg']]+[(0,0,t)for t in twists],float)
    count=cfg['random_poses']
    rng=np.random.default_rng(cfg['seed'])
    total=len(fan)*len(balls)+count
    angles={n:np.zeros((total,3)) for n in pivots}
    groups={}
    for k,n in enumerate(balls):
        start=k*len(fan)
        groups[n]=slice(start,start+len(fan))
        angles[n][groups[n]]=fan
        if count:
            target=np.column_stack([rng.uniform(0,360,count),
                np.r_[rng.uniform(0,18,count//2),rng.uniform(15,20,count-count//2)],
                rng.uniform(-90,90,count)])
            angles[n][-count:]=target
    if count:
        groups['combined']=slice(total-count,total)
        for n in pivots:
            if n not in balls:
                angles[n][-count:,2]=rng.uniform(-90,90,count)
    return angles,groups


def required_path(data,pose,step):
    """Euler XYZ, matching the existing planner and the renderer."""
    require(set(pose)<=set(joints(data)) and 0<step<=5,'unknown requested joint or step')
    size=max((abs(v) for g in pose.values() for v in g.values()),default=0)
    times=np.linspace(0,1,max(1,math.ceil(size/step))+1)
    out={}
    for n,c in joints(data).items():
        lim=LIMITS[c['joints'][0]['type']]
        for a,v in pose.get(n,{}).items():
            require(a in lim and lim[a][0]<=v<=lim[a][1],'unsupported target angle')
        out[n]=times[:,None]*np.array([pose.get(n,{}).get(a,0.)for a in 'XYZ'])
    return out


def matrices(data,angles,*,euler=False):
    count=len(next(iter(angles.values())))
    T={'body':np.tile(np.eye(4),(count,1,1))}
    for cut in data['cuts']:
        n=cut['child']
        parent=T[cut['parent']]
        for j in cut['joints']:
            if 'pin'in j:T[j['pin']]=parent
        if n not in angles:
            T[n]=parent
            continue
        require(angles[n].shape==(count,3) and np.isfinite(angles[n]).all(),'bad pose samples')
        x,y,z=frame(cut).T
        a,b,d=np.deg2rad(angles[n]).T
        def R(v):return Rotation.from_rotvec(v)
        roll=R(z*d[:,None])
        if euler:
            rot=R(x*a[:,None])*R(y*b[:,None])*roll
        else:
            rot=R((np.cos(a[:,None])*x+np.sin(a[:,None])*y)*b[:,None])*roll
        ctr=np.array(cut['joints'][0]['center_mm'])
        M=T['body'].copy()
        M[:,:3,:3]=rot.as_matrix()
        M[:,:3,3]=ctr-rot.apply(ctr)
        T[n]=parent@M
        delta=np.einsum('ijk,k->ij',T[n]-parent,np.r_[ctr,1])
        require(np.max(np.abs(delta))<1e-7,'moving pivot separated during trajectory')
    require(set(T)==set(data['parts']),'incomplete motion hierarchy')
    return T


def band_hit(hit,j,tolerance=.01):
    """Bound every intersection triangle radially, not only its centroid."""
    if not hit.num_tri():return True
    mesh=hit.to_mesh64()
    tri=np.asarray(mesh.vert_properties[:,:3])[mesh.tri_verts]-j['center_mm']
    mid=tri.mean(axis=1)
    lo=np.einsum('ijk,ik->ij',tri,mid/np.maximum(np.linalg.norm(mid,axis=1)[:,None],1e-9)).min()
    r=j['diameter_mm']/2
    return lo>=r-tolerance and np.linalg.norm(tri,axis=2).max()<=r+tolerance


def deviation(hit,j=None):
    v=volume(hit)
    if j is None or v<=EPS:return v
    if band_hit(hit,j):return 0.
    return sum(volume(p) for p in hit.decompose() if not band_hit(p,j))


class Screen:
    def __init__(self,scene,data):
        self.data=data
        self.scene=scene
        self.solid={n:to_solid(m) for n,m in scene.items()}
        self.trees={n:Tree(m.triangles)for n,m in scene.items()}
        self.pairs={}
        self.clip={}
        for n,c in joints(data).items():
            j=c['joints'][0]
            if j['type']!='ball':continue
            center=j['center_mm']
            r=j['diameter_mm']/2
            cap=scene[n].triangles
            closest=tm.triangles.closest_point(cap,np.broadcast_to(center,(len(cap),3)))
            low=float(np.linalg.norm(closest-center,axis=1).min())
            require(low>=r-.009,f'{n}: nominal ball contact band exceeded')
            tri=scene[c['parent']].triangles
            keep=np.max(np.linalg.norm(tri-center,axis=2),axis=1)>r+.009
            p=(c['parent'],n)
            self.pairs[p]=(Tree(tri[keep]),j)
            self.clip[n]=dict(smallest_radius_mm=low,ball_radius_mm=r,
                              discarded_inner_triangles=int((~keep).sum()),tolerance_mm=.009)

    def neutral(self):
        rows=[]
        for x,y in itertools.combinations(self.scene,2):
            if (y,x) in self.pairs:x,y=y,x
            hit=self.solid[x]^self.solid[y]
            raw=volume(hit)
            j=self.pairs.get((x,y),(None,None))[1]
            actual=deviation(hit,j)
            kind='clear'
            if raw>EPS and actual<=EPS:kind='nominal_ball_contact'
            if actual>EPS:
                # A flat mating surface may move a few microns at STL round-trip.
                for c in self.data['cuts']:
                    if {x,y}=={c['child'],c['parent']} and c['joints'][0]['type'] not in LIMITS:
                        pts=np.asarray(hit.to_mesh64().vert_properties)[:,:3]
                        d=np.max(np.abs(np.einsum('ij,j->i',pts-c['origin_mm'],c['normal'])))
                        if d<1.e-5:
                            kind='flat_float32_roundoff'
                            actual=0.
            require(actual<=EPS,f'rest collision {x} / {y}: {actual} mm3')
            rows.append(dict(parts=[x,y],overlap_mm3=raw,classification=kind))
        return rows

    def evaluate(self,T,eligible=None,*,exact=False):
        count=len(T['body'])
        eligible=np.ones(count,bool) if eligible is None else eligible
        blocked=np.zeros(count,bool)
        marks={}
        filtered=0
        checked=0
        for x,y in itertools.combinations(self.scene,2):
            if T[x] is T[y]:continue
            if (y,x) in self.pairs:x,y=y,x
            # Skip identical relative transforms already tested in neutral().
            rel=np.linalg.inv(T[x])@T[y]
            ids=np.flatnonzero(eligible & (np.abs(rel-np.eye(4)).max(axis=(1,2))>1e-9))
            if not len(ids):continue
            tree,j=self.pairs.get((x,y),(self.trees[x],None))
            possible=ids if exact else ids[tree.intersect(self.trees[y],rel[ids])]
            filtered+=len(possible)
            for i in possible:
                if blocked[i] and not exact:continue
                moved=self.solid[y].transform(T[y][i,:3])
                anchor=self.solid[x].transform(T[x][i,:3])
                hit=anchor^moved
                if j and volume(hit)>EPS:
                    hit=hit.transform(np.linalg.inv(T[x][i])[:3])
                overlap=deviation(hit,j)
                checked+=1
                if overlap>EPS:
                    blocked[i]=True
                    mark=dict(pair=[x,y],overlap_mm3=overlap)
                    if j and 'seam' in j:
                        # Hit is already in the parent frame. A point on the cap
                        # moves on a sphere about this actual pivot.
                        points=np.asarray(hit.to_mesh64().vert_properties)[:,:3]
                        radii=np.linalg.norm(points-j['center_mm'],axis=1)
                        mark['outer_contact_mm']=float(radii.max())
                    marks.setdefault(int(i),[]).append(mark)
        return blocked,marks,dict(positive_pairs=int(filtered),boolean_checks=checked)


def subtree(data,root):
    names=descendants(data['cuts'],root)
    return names|{j['pin'] for c in data['cuts'] if c['parent'] in names for j in c['joints'] if 'pin' in j}


def entry_paths(screen,spacing=.20,*,contact_masks=None):
    """Withdraw one connected subtree along its recorded axis, with other parts in place.

    The swivel press fit additionally has a compressed-finger check during construction.
    Neither check can validate the material's elastic behaviour.
    """
    from articulated_ball import _cylinder
    report={}
    data=screen.data
    for c in data['cuts']:
        n=c['child']
        parent=c['parent']
        j=c['joints'][0]
        axis=frame(c)[:,2]
        F=local_frame(c)
        mobile=subtree(data,n)
        fixed=set(screen.solid)-mobile
        parts=screen.solid.copy()
        if j['type']=='ball':
            h=j['center_offset_mm']
            mask=_cylinder(j['diameter_mm']/2+.025,-h-.10,.005).transform(F[:3])
            parts[n]=parts[n]-mask
            exemption='flexing socket lip to equator'
        elif j['type']=='swivel':
            mask=_cylinder(j['socket_diameter_mm']/2+.01,-.03,j['depth_mm']).transform(F[:3])
            parts[parent]=parts[parent]-mask
            exemption='split pin only, compressed travel checked on construction'
        else:
            exemption='none'
        lands=(contact_masks or {}).get(n,{})
        if lands:
            for i,(_,moving) in lands.items():
                require(0<=i<len(c['joints']) and c['joints'][i]['type']=='d_peg' and
                        moving==(c['joints'][i].get('peg_on','parent')=='parent'),'invalid elastic exception')
            exemption=('cam on one elastic tab, matching peg only' if len(lands)==1 else
                       'elastic cams on matching pegs only')
        def projection(name):
            return np.einsum('ij,j->i',parts[name].to_mesh64().vert_properties[:,:3],axis)
        travel=max(0.,max(projection(i).max()for i in fixed)-min(projection(i).min()for i in mobile))+.5
        steps=math.ceil(travel/spacing)+1
        peak=0.
        # Rest overlaps at the first sample are independently classified in neutral().
        for index,distance in enumerate(np.linspace(0,travel,steps)[1:],1):
            for b in sorted(mobile):
                moved=parts[b].translate(axis*distance)
                box=moved.bounding_box()
                for a in sorted(fixed):
                    other=parts[a].bounding_box()
                    if any(box[k+3]<other[k] or box[k]>other[k+3]for k in range(3)):continue
                    contact=parts[a]^moved
                    if lands and a==parent and b==n:
                        for mask,moving in lands.values():
                            contact=contact-(mask.translate(axis*distance) if moving else mask)
                    overlap=volume(contact)
                    require(overlap<=EPS,f'assembly path {n} at {distance:.3f} mm: {a}/{b} overlap {overlap:g}')
                    peak=max(peak,overlap)
        report[n]=dict(parent=parent,moving=sorted(mobile),axis=axis.tolist(),samples=steps,
            travel_mm=float(travel),max_step_mm=spacing,exemption=exemption,
            max_external_overlap_after_departure_mm3=peak,physical_verified=False)
    return report


def loads(scene,data,preset,pose):
    """Recalculate downstream solid weight and moment with the actual post-split pivot."""
    out={}
    for n,c in joints(data).items():
        downstream=sorted(subtree(data,n))
        j=c['joints'][0]
        mass=np.asarray([scene[p].volume for p in downstream])*preset['density_g_cm3']/1000
        xyz=np.stack([scene[p].center_mass for p in downstream])
        com=np.average(xyz,axis=0,weights=mass)
        pivot=np.array(j['center_mm'])
        axis=frame(c)[:,2]
        lever=com-pivot
        if j['type']=='swivel':lever=np.cross(axis,lever)
        weight=mass.sum()*.00980665
        posed=np.array([pose[p][:3,:3]@pt+pose[p][:3,3] for pt,p in zip(xyz,downstream)])
        origin=pose[n][:3,:3]@pivot+pose[n][:3,3]
        delta=np.average(posed,axis=0,weights=mass)-origin
        moment=np.cross(delta,[0,0,-weight])
        if j['type']=='swivel':moment=moment@(pose[n][:3,:3]@axis)
        bound=float(weight*np.linalg.norm(lever))
        out[n]=dict(children=downstream,center_mm=pivot.tolist(),solid_mass_g=float(mass.sum()),
                    com_mm=com.tolist(),lever_mm=float(np.linalg.norm(lever)),gravity_bound_nmm=bound,
                    required_nmm=bound*preset.get('min_hold_ratio',1.2),
                    demo_gravity_nmm=float(np.linalg.norm(moment)),measured_nmm=None,status='pending')
    return out


class BlockedPath(ValueError):
    def __init__(self, marks):
        self.marks = marks
        super().__init__(f"requested motion blocked: {list(marks.items())[:2]}")


def pose_evidence(screen,target,step,density_cfg):
    commands=required_path(screen.data,target,step)
    T=matrices(screen.data,commands,euler=True)
    fail,marks,details=screen.evaluate(T,exact=True)
    if fail.any():raise BlockedPath(marks)
    end={n:v[-1] for n,v in T.items()}
    tips={}
    for n,c in joints(screen.data).items():
        vertices=screen.scene[n].vertices
        ctr=c['joints'][0]['center_mm']
        idx=np.linalg.norm(vertices-ctr,axis=1).argmax()
        marker=vertices[idx]
        tips[n]=dict(local_reference_mm=marker.tolist(),trajectory_mm=np.einsum(
            'ijk,k->ij',T[n][:,:3],np.r_[marker,1]).tolist())
    return dict(angles_deg=target,samples=len(T['body']),transforms={n:v.tolist()for n,v in end.items()},
                checks=details,markers=tips,load=loads(screen.scene,screen.data,density_cfg,end))


def retained(angles,groups,reference,blocked,marks):
    require(reference.shape==blocked.shape and reference.dtype==blocked.dtype==np.bool_,'bad pose masks')
    loss=(~reference)&blocked
    lost=[dict(sample=int(i),angles={n:arr[i].tolist()for n,arr in angles.items()},intersections=marks[int(i)])
          for i in np.flatnonzero(loss)]
    return dict(samples=len(loss),baseline_passed=int((~reference).sum()),lost=len(lost),
                retained=int(((~reference)&(~blocked)).sum()),lost_poses=lost,
                groups={n:dict(samples=int(len(loss[g])),baseline_passed=int((~reference[g]).sum()),
                               lost=int(loss[g].sum()))for n,g in groups.items()})


def test_grid(screen,angles,groups,base_blocked=None,*,complete=False,first_hits=None):
    T=matrices(screen.data,angles)
    eligible=None if base_blocked is None or complete else ~base_blocked
    bad,marks,stats=screen.evaluate(T,eligible)
    if first_hits is not None:
        first_hits.update({i:tuple(rows[0]['pair']) for i,rows in marks.items()})
    # Control sample of negative surface tests with full solid intersections.
    ids=np.flatnonzero(~bad if eligible is None else (eligible&~bad))
    check=np.zeros(len(bad),bool)
    check[np.random.default_rng(333).choice(ids,min(80,len(ids)),replace=False)]=True
    secondary,_,_=screen.evaluate(T,check,exact=True)
    require(not secondary.any(),'overlap found in a BVH-negative pose, review required')
    result=dict(stats=stats,independent_boolean_negatives=int(check.sum()),contact_mask=screen.clip)
    if base_blocked is not None:
        result.update(retained(angles,groups,base_blocked,bad,marks))
        if complete:
            result.update(passed=int((~bad).sum()), gained=int((base_blocked & ~bad).sum()))
    else:
        result.update(samples=len(bad),passed=int((~bad).sum()))
    return bad,result
