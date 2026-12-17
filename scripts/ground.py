"""Track connected, persistent sole patches upward from the bed in assembled space."""
from __future__ import annotations
import numpy as np
from scipy.spatial import ConvexHull,QhullError
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

def area(points):
    if len(points)<3:return 0.
    try:return float(ConvexHull(points[:,:2]).volume)
    except QhullError:return 0.

def groups(v,edges,h):
    ix=np.flatnonzero(v[:,2]<=h+1e-7)
    if len(ix)<3:return
    sub=np.full(len(v),-1,np.int32)
    sub[ix]=np.arange(len(ix))
    pairs=sub[edges]
    pairs=pairs[pairs.min(axis=1)>=0]
    graph=coo_matrix((np.ones(len(pairs),np.int8),pairs.T),shape=(len(ix),len(ix)))
    n,labels=connected_components(graph,directed=False)
    for k in range(n):
        subset=ix[labels==k]
        if len(subset)>=3:yield subset

def geometry(row,H):
    # Refuse to convert several toe bumps on one side, or a single pad, into paired feet.
    if len(row) not in (2,4):return False
    centers=np.array([r['xy'] for r in row])
    a=np.array([r['area'] for r in row])
    if min(a)<.00007*H**2 or min(a)/max(a)<.125:return False
    span=np.ptp(centers,axis=0)
    if len(row)==2:
        return span[0]>.03*H and span[1]<max(.085*H,span[0]*.85)
    # Four shallow pads can also be the heels and toe boxes of two boots.
    if min(span)<.035*H or span[1]<max(.12*H,span[0]*.30) or area(centers)<.35*np.prod(span):return False
    # Require a fore and a hind pair, with bilateral spacing on each.
    order=centers[centers[:,1].argsort()]
    return (order[2,1]-order[1,1]>.2*span[1] and
            all(abs(a[0]-b[0])>.2*span[0] for a,b in (order[:2],order[2:])))

def trace(meshes,world,expected=None):
    z=min(v[:,2].min() for v in world.values())
    H=float(max(v[:,2].max() for v in world.values())-z)
    def failure(detail):
        return [],dict(method='ambiguous',reason=detail,count=0,bands=history)
    history=[]
    if H<=0:return failure('no height')
    floor_candidates={}
    # Additional elevated shells have no path to a sole. Do not let a later branch replace
    # one of two feet after they have merged into a common leg or skirt.
    levels=np.unique(np.round(np.r_[np.array([.02,.05,.10,.15,.2,.3,.4,.6,.8,1,1.4,2.,3.,4.]),
                    H*np.array([.001,.003,.006,.01,.015,.025,.035,.05,.065])],6))
    levels=levels[levels<=.067*H]
    if not len(levels):return failure('below inspection scale')
    for name,v in world.items():
        if v[:,2].min()>z+levels[-1]:continue
        ids=meshes[name].edges
        ids=ids[(v[ids,2].max(1)<=z+levels[-1]+1e-6)]
        floor_candidates[name]=v,ids
    prior=[]; runs=[]
    for level in levels:
        row=[]
        for name,(v,edges) in floor_candidates.items():
            for ix in groups(v,edges,z+level):
                pts=v[ix]
                a=area(pts)
                if a<.000028*H**2:continue
                xy=(pts.max(0)[:2]+pts.min(0)[:2])/2
                row.append(dict(name=name,xy=xy,area=a,min=float(pts[:,2].min()),ids=ix))
        history.append([float(level),len(row)])
        if not geometry(row,H) or any(p['min']>z+min(4.,.025*H) for p in row):
            prior=[]
            continue
        # Each sole at this level must contain exactly one previous seed and vice versa.
        forward=[[q['name']==p['name'] and np.any(q['ids']==p['ids'][0]) for q in row] for p in prior]
        linked=(len(row)==len(prior) and np.all(np.sum(forward,axis=0)==1) and np.all(np.sum(forward,axis=1)==1))
        if linked:
            runs[-1].append((level,row))
        else:
            runs.append([(level,row)])
        prior=row
    good=[r for r in runs if len(r)>=2 and r[-1][0]-r[0][0]>=min(.029,H*.0008)]
    if not good:return failure('no pair of levels retained distinct, balanced sole patches')
    # A four-point fan can be real paws or a late tail. Accept four only with a stable
    # front/back pairing. A contradictory early track stays unresolved.
    first=good[0]
    if len(first[0][1])==4:
        # A second pair must remain separate beyond a sole tread thickness.
        merged=next((r for r in good if len(r[0][1])==2 and first[-1][0]<r[0][0]<H*.012
                      and r[-1][0]>H*.03),None)
        if merged:first=merged
    if len(first[0][1])==2:
        four=next((r for r in good if len(r[0][1])==4 and r[-1][0]>first[0][0] and r[0][0]<=min(4.,.025*H)),None)
        if four and len(four)>=3:first=four
    count=len(first[0][1])
    if expected and count!=expected:return failure('grounded groups disagree with intended support count')
    level,row=next((x for x in first if x[0]>=min(.8,.01*H)),first[-1])
    # A thin, late contact must not stand in for an entire missing foot.
    if len(row)==2 and any(r['min']-z>min(1.5,.012*H) for r in row):
        return failure('suspect raised extremity')
    row=sorted(row,key=lambda p: (p['xy'][1] if count==4 else 0,p['xy'][0]))
    patches=[(r['name'],world[r['name']][r['ids']]) for r in row]
    summary=dict(method='tracked_soles',count=count,from_mm=float(first[0][0]),to_mm=float(first[-1][0]),sample_mm=float(level),
        tracked_levels=len(first),bands=history,
        soles=[dict(part=r['name'],center_xy_mm=r['xy'].round(4).tolist(),z_min_mm=round(r['min'],6),
                    area_proxy_mm2=round(r['area'],4)) for r in row])
    return patches,summary

def master_track(mesh,expected=None):
    return trace({'body':mesh},{'body':np.asarray(mesh.vertices)},expected)

def bearing_surface(mesh):
    """Geometric support across five near-plane tolerances for sitting and continuous bodies.
    No invented left/right feet. Whole uniform solid COM is only a stability proxy.
    """
    from physical_review import BANDS,support_margin
    v=np.asarray(mesh.vertices)
    H=float(mesh.extents[2])
    z=float(v[:,2].min())
    if H<=0 or not mesh.is_volume:return dict(status='unknown',bands=[])
    top=z+max(BANDS)+1e-6
    e=mesh.edges_unique
    e=e[v[e,2].min(1)<=top]
    center=mesh.center_mass
    rows=[]
    for h in BANDS:
        clip=z+h
        a,b=v[e[:,0]],v[e[:,1]]
        ids=(a[:,2]<=clip)^(b[:,2]<=clip)
        a,b=a[ids],b[ids]
        exact=a+(b-a)*((clip-a[:,2])/(b[:,2]-a[:,2]))[:,None]
        patch=np.vstack([v[v[:,2]<=clip],exact])
        margin=support_margin(patch[:,:2],center[:2])
        area_mm2=area(patch)
        components=sum(area(v[ix])>H**2*.00003 for ix in groups(v,e,clip))
        rows.append(dict(band_mm=h,margin_mm=margin,hull_mm2=round(area_mm2,5),
                         connected_patches=components))
    status='unknown'
    margins=[v['margin_mm'] for v in rows if v['margin_mm'] is not None]
    if len(margins)==len(rows):
        status='within' if min(margins)>0 else 'outside' if max(margins)<=0 else 'sensitive'
    wide=all(x['connected_patches']==1 and x['hull_mm2']>H**2*.01 for x in rows[-2:])
    return dict(status=status,broad_connected=bool(wide),bands=rows,uniform_com_mm=center.round(5).tolist(),
        physical_tested=False,assumption='uniform solid density, base absent, oriented surface, no impact or joint forces')
