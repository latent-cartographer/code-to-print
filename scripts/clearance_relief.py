"""Measure exterior gaps and cut local motion envelopes, without moving a pivot.

The search cloud is an approximation used only to propose removal. Protected
stock, topology, silhouette, assembly and movement are checked on the result.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import math

import manifold3d as md
import numpy as np
from scipy.ndimage import maximum_filter, gaussian_filter, label
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation
from scipy.stats import qmc
from skimage.measure import marching_cubes
import trimesh as tm

from assembly_geometry import EPS, Solid, check_part, require, volume
from revision_core import identity, joints, local_frame, to_mesh, to_solid
from revision_motion import pose_grid, Tree


def witnesses(report, data):
    """Only direct pivot contacts on poses that really passed the original test."""
    links=joints(data)
    out=defaultdict(dict)
    for row in report.values():
        if row['status']!='rejected' or row.get('repair',{}).get('method')=='clearance':continue
        for key in ('grid','challenge'):
            for event in row.get(key,{}).get('lost_poses',[]):
                for hit in event['intersections']:
                    x,y=hit['pair']
                    if y in links and links[y]['parent']==x and links[y]['joints'][0]['type']=='ball':
                        out[y][(key,event['sample'])]=event['angles'][y]
    return {n:[dict(suite=k,sample=i,angles=v) for (k,i),v in sorted(items.items())]
            for n,items in sorted(out.items())}


def rotations(angles):
    """Local relative rotations. Ancestors cancel when comparing a direct pair."""
    a,b,c=np.deg2rad(np.asarray(angles)).T
    bend=np.c_[np.cos(a)*b,np.sin(a)*b,np.zeros_like(b)]
    return (Rotation.from_rotvec(bend)*Rotation.from_rotvec(np.c_[np.zeros((len(c),2)),c])).as_matrix()


def _sphere(r):
    return Solid.sphere(r,64)


def measure(scene,data,cfg,refs):
    """Use triangle distances after read-back. Exclude the intentional bore and post."""
    cap=cfg['external_gap_mm']
    out=dict(search_cap_mm=cap,target_mm=cap/2,links={},tight=[])
    for n,items in refs.items():
        c=joints(data)[n]
        j=c['joints'][0]
        inner=max(j['socket_diameter_mm']/2+2*j['min_wall_mm']+.65,
                  .8*j.get('seam',{}).get('outer_mm',0.))
        limit=cfg['ball_joints'][n]['region_mm']
        require(inner<limit,'no exterior margin region')
        band=_sphere(limit)-_sphere(inner)
        local=np.linalg.inv(local_frame(c))[:3]
        fixed,free=[to_solid(scene[k]).transform(local)^band for k in (c['parent'],n)]
        require(volume(fixed)>EPS and volume(free)>EPS,'empty exterior margin region')
        points=np.unique([item['angles'] for item in items],axis=0,return_inverse=True)
        angles,indices=points
        distances=[round(float(fixed.min_gap(free.transform(np.c_[m,np.zeros(3)]),cap)),6)
                   for m in rotations(angles)]
        ordered=np.asarray(distances)[indices.ravel()]
        require(np.isfinite(ordered).all() and ordered.min()>=0,'bad distance query')
        out['links'][n]=dict(inner_mm=inner,outer_mm=limit,minimum_mm=float(ordered.min()),
                  witnesses=[dict(**item,gap_mm=float(g)) for item,g in zip(items,ordered)])
        if ordered.min()<out['target_mm']:out['tight'].append(n)
    return out


def _local_points(solid,local,inner,limit,spacing):
    # A dense sampling of a local strip only, not a remesh of the figurine.
    mesh=to_mesh(solid.transform(local[:3]))
    tri=mesh.triangles
    rr=np.linalg.norm(tri,axis=2)
    use=(rr.max(1)>inner)&(rr.min(1)<limit)
    coords=tri[use].reshape(-1,3)
    require(0<len(coords)<2500000,'local sampling region is unavailable')
    verts,_=tm.remesh.subdivide_to_size(coords,np.arange(len(coords)).reshape(-1,3),spacing,max_iter=8)
    rr=np.linalg.norm(verts,axis=1)
    return np.unique(verts[(rr>=inner)&(rr<=limit)].round(6),axis=0)


def _nearby(full,other,spacing):
    """Mark a coarse occupancy grid to avoid all-pairs distance calculations."""
    half=int(np.ceil(max(np.linalg.norm(v,axis=1).max() for v in (full,other))/spacing))+3
    require((2*half+1)**3<=25000000,'clearance grid too large')
    bins=np.zeros((2*half+1,)*3,np.uint8)
    def address(vertices):return tuple((np.floor(vertices/spacing).astype('i')+half).T)
    bins[address(full)]=1
    cells=maximum_filter(bins,size=5,mode='constant')
    return lambda v:v[cells[address(v)]!=0]


def _cloud(data,cfg,n,fixed,free):
    """Gather each contact patch in both local frames. No reference to a prior design."""
    from pose_challenge import challenge
    c=joints(data)[n]
    j=c['joints'][0]
    local=np.linalg.inv(local_frame(c))
    gap=cfg['external_gap_mm']
    radius=j['seam']['outer_mm']
    limit=cfg['ball_joints'][n]['region_mm']
    require(radius+gap*.5<limit,'no room for a local sweep')
    # Supplement only the manufacturing search. These probes are not counted as
    # accepted poses or added to the validation totals.
    tilt=max(cfg['tilt_deg'])
    sample=qmc.Sobol(3,scramble=True,seed=int(identity('shell-sweep/1')[:8],16)).random_base2(14)
    extra=np.c_[360*sample[:,0],tilt*np.sqrt(sample[:,1]),180*sample[:,2]-90]
    angles=np.unique(np.vstack([pose_grid(data,cfg)[0][n],challenge(data,cfg)[0][n],extra]),axis=0)
    turns=rotations(angles)
    step=gap*.43
    parent,child=[_local_points(s,local,radius+gap/8,limit+gap,step) for s in (fixed,free)]
    require(len(parent) and len(child),'empty clearance point set')
    tree=cKDTree(parent)
    child=child[child[:,2]<=parent[:,2].max()+limit*math.sin(math.radians(tilt))+2*gap]
    require(len(child)>0,'surfaces cannot approach')
    near=_nearby(parent,child,gap)
    thin=child[np.unique(np.round(child/(.6*gap)),axis=0,return_index=True)[1]]
    def moved(v,t):return near(np.einsum('ij,kj->ik',v,t))
    print(f"[margin] {n}: {len(angles)} directions; sampling {len(parent)} / {len(child)} exterior points",flush=True)
    proposals=[]
    for i,t in enumerate(turns):
        p=moved(thin,t)
        if not len(p):continue
        if tree.query(p,distance_upper_bound=gap*1.1)[0].min()<=gap:
            proposals.append(i)
    print(f'[margin] {n}: {len(proposals)} broad-phase hits',flush=True)
    require(proposals,'no nearby surfaces')
    # Do not build a cutter from a deeply intersecting command. The BVH here
    # culls only tool proposals, never the final solid checks.
    zone=_sphere(limit+gap)-_sphere(max(.8*radius,j['diameter_mm']))
    patches=[to_mesh(s.transform(local[:3])^zone) for s in (fixed,free)]
    a,b=[Tree(m.triangles) for m in patches]
    transforms=np.tile(np.eye(4),(len(proposals),1,1))
    transforms[:,:3,:3]=turns[proposals]
    clear=np.asarray(proposals)[~a.intersect(b,transforms)]
    outward,inward,ids=[],[],[]
    for i in clear:
        t=turns[i]
        pts=moved(child,t)
        if not len(pts):continue
        if tree.query(pts,distance_upper_bound=gap*2/3)[0].min()>=gap*2/3:continue
        dist,idx=tree.query(pts,k=4,distance_upper_bound=1.3*gap)
        ids.append(i)
        outward.append(pts[dist[:,0]<1.3*gap])
        indices=np.unique(idx[idx<len(parent)])
        inward.append(np.einsum('ij,jk->ik',parent[indices],t))
        require(len(ids)<=2500,'too many close contacts for local correction')
    require(ids,'no eligible exterior contacts')
    clouds={k:np.unique(np.concatenate(v).round(5),axis=0)
            for k,v in [('child',inward),('parent',outward)]}
    evidence=dict(method='shell-sweep/1',directions=len(angles),near=len(ids),step_mm=step,
                  angles_sha256=identity(angles[ids].tolist()))
    return clouds,evidence


def _cutter(points,gap):
    """A rounded swept tool. The level set is never used as the printed model."""
    reach=.75*gap
    dx=gap/5
    lo,hi=points.min(0)-reach-3*dx,points.max(0)+reach+3*dx
    dims=tuple(np.ceil((hi-lo)/dx).astype(int)+1)
    if math.prod(dims)>7000000:
        # Do not allocate one huge volume for small patches on opposite sides.
        step=2*reach+6*dx
        indices=np.floor((points-lo)/step).astype(int)
        cells=np.zeros(indices.max(axis=0)+1,bool)
        cells[tuple(indices.T)]=True
        labels,num=label(cells,np.ones((3,)*3,int))
        if num>1:
            assignment=labels[tuple(indices.T)]
            solids=[_cutter(points[assignment==i],gap) for i in range(1,num+1)]
            return Solid.batch_boolean(solids,md.OpType.Add)
    require(math.prod(dims)<=22000000,f'sweep is not local {dims}')
    field=np.empty(dims,'f')
    tree=cKDTree(points)
    ceiling=reach+5*dx
    for i in range(0,len(field),8):
        slab=field[i:i+8]
        xyz=lo+(np.indices(slab.shape).reshape(3,-1).T+[i,0,0])*dx
        dist=tree.query(xyz,distance_upper_bound=ceiling)[0]
        slab[:]=np.minimum(dist.reshape(slab.shape),ceiling)
    smooth=gaussian_filter(field,.95)
    require(float(smooth.min())<reach<float(smooth.max()),'empty sweep')
    v,f,_,_=marching_cubes(smooth,level=reach,spacing=(dx,)*3,allow_degenerate=False)
    mesh=tm.Trimesh(v+lo,f)
    if mesh.volume<0:mesh.invert()
    require(mesh.is_volume,'invalid tool')
    return to_solid(mesh)


def apply(assembly,data,cfg,profile,cache=None):
    """Subtract a narrow tool only. Protect every existing attachment on that side."""
    cache={} if cache is None else cache
    ledger={}
    for n,p in profile.items():
        side=p.get('clearance_side')
        if not side:continue
        require(side in ('parent','child'),'unknown clearance side')
        c=joints(data)[n]
        target=c[side]
        a,b=(assembly.parts[c[k]] for k in ('parent','child'))
        # Share the samples only between the two trials of the exact same geometry.
        key=(n,identity({k:{t:v for t,v in o.items() if t!='clearance_side'}
                         for k,o in profile.items()}),identity(ledger))
        if key not in cache:cache[key]=_cloud(data,cfg,n,a,b)
        clouds,evidence=cache[key]
        points=clouds[side]
        tool=_cutter(points,cfg['external_gap_mm']).transform(local_frame(c)[:3])
        guard=Solid.batch_boolean(assembly.guards[target],md.OpType.Add)
        stock=assembly.parts[target]
        result=stock-(tool-guard)
        check_part(result,'local clearance '+n)
        removed=stock-result
        loss=volume(removed)
        require(EPS<loss<.01*volume(stock) and volume(result-stock)<=EPS and
                volume(removed^guard)<=EPS,'outside local stock or reserved joint changed')
        assembly.parts[target]=result
        ledger[n]=dict(**evidence,part=target,side=side,removed_mm3=loss,points=len(points),
                       tool_radius_mm=round(.75*cfg['external_gap_mm'],8),guard_overlap_mm3=volume(removed^guard),
                       point_sha256=hashlib.sha256(points.astype('<f8').tobytes()).hexdigest())
    return ledger


def verify(d,data,task,records,check):
    """Certify the actual counterexample set and the selected side of every cut."""
    from revision_core import digest, read
    file=d/'clearance.json'
    report=read(file)
    selected=check['winner']
    start=report['provisional']
    first,final=report['initial'],report['final']
    require(digest(file)==check['clearance_sha256'] and report['selected']==selected and
            first==records[start]['margin'] and final==records[selected]['margin'] and
            report['relief']==records[selected].get('relief',{})==data.get('clearance_relief',{}),
            'movement clearance evidence changed')
    refs=witnesses(records,data)
    for entry in (first,final):
        cap=task['revision']['external_gap_mm']
        require(entry['search_cap_mm']==cap and entry['target_mm']==cap/2
                and set(entry['links'])==set(refs),'wrong margin test range')
        tight=[]
        for n,probes in refs.items():
            v=entry['links'][n]
            rows=v['witnesses']
            require([{k:t[k]for k in ('suite','sample','angles')}for t in rows]==probes and
                    all(0<=row['gap_mm']<=cap+1e-6 for row in rows) and
                    v['minimum_mm']==min(row['gap_mm'] for row in rows),'wrong clearance distance or samples')
            if v['minimum_mm']<entry['target_mm']:tight.append(n)
        require(tight==entry['tight'],'false sampling clearance status')
    if start!=selected:
        trace=records[selected]['repair']
        require(trace['method']=='clearance' and trace['parent']==start and
                trace['links']==first['tight'] and set(trace['links'])==set(report['relief']),
                'clearance search not linked to its reference')
        for n,item in report['relief'].items():
            require(item['guard_overlap_mm3']<=EPS and item['removed_mm3']>EPS and
                    0<item['near']<=item['directions'] and item['side']==trace['side']
                    and item['part']==joints(data)[n][item['side']] and
                    records[selected]['profile'][n]['clearance_side']==item['side'],'incorrect stock relief')
    else:require(not report['relief'],'unexpected extra stock relief')
    expected=('unresolved' if final['tight'] else 'measured') if refs else 'no_matching_contacts'
    require(report['status']==expected and
            (task.get('seam_mode') not in ('auto','require') or not final['tight']),
            'unresolved clearance in an automatic release')
    return digest(file)
