"""Look for exposed thin branches and independent contact patches behind a broad body.

The detected anchors are candidates, never a substitute for examining all projections.
Supports lateral flat tips, raised plumes and upright rear stems on four paws.
"""
from __future__ import annotations
import numpy as np
from scipy import ndimage as nd
from skimage.draw import polygon
from revision_core import to_solid as as_solid
from assembly_geometry import require

def occupancy(mesh,lo,hi,N=208):
    """Scan-convert even/odd outlines only in the band carrying the feature."""
    solid=as_solid(mesh)
    lower,upper=np.asarray(mesh.bounds)
    pitch=mesh.extents[2]/N
    origin=lower-np.array([2.,2.,0.])*pitch
    origin[2]+=max(0.,lo-.12)*mesh.extents[2]
    size=np.ceil((upper-origin)/pitch).astype(int)+3
    size[2]=min(size[2],int((hi+.12-max(0.,lo-.12))*N)+2)
    require(size.min()>0 and size.max()<800 and size.prod()<=20000000,'feature exceeds audit grid')
    grid=np.zeros(tuple(size),bool)
    for z in range(size[2]):
        shape=solid.slice(float(origin[2]+z*pitch+.00001))
        for outline in shape.to_polygons():
            projected=(outline-origin[:2])/pitch
            x,y=polygon(*projected.T,shape=size[:2])
            grid[x,y,z]^=True
    return grid,origin,pitch

def components(grid,radius,lo,hi,reach):
    dist=nd.distance_transform_edt(grid)
    core=dist>=radius
    if not core.any():return []
    gap=nd.distance_transform_edt(~core)
    residual=grid&(gap>radius+.80)
    label,n=nd.label(residual,np.ones((3,3,3)))
    regions=[]
    for idx,sl in enumerate(nd.find_objects(label),1):
        if max(s.stop-s.start for s in sl)<.33*reach:continue
        roi=label[sl]==idx
        if roi.sum()<max(20,.012*reach**3):continue
        points=np.argwhere(roi)+np.array([s.start for s in sl])
        x,y,z=points.T
        distal=gap[x,y,z]-radius
        if (distal.max()<.25*reach or z.max()<lo or z.min()>hi or
            not (lo-2<=z[distal.argmax()]<=hi+2)):continue
        seeds=roi&(gap[sl]<=radius+2.25)
        touch=nd.label(nd.binary_dilation(seeds,iterations=1),np.ones((3,3,3)))[0]
        contacts=np.bincount(touch[seeds])
        links=[]
        for k in np.flatnonzero(contacts>=max(4,.12*seeds.sum())):
            ids=np.argwhere(seeds&(touch==k))
            links.append((ids.mean(axis=0)+np.array([s.start for s in sl])).tolist())
        end=points[distal>.78*distal.max()].mean(axis=0)
        regions.append(dict(voxels=int(len(points)),span=np.ptp(points,0).tolist(),
                       tip=end.tolist(),attachments=links))
    return regions

def flat_branches(mesh,reference):
    if 'visible_z_fraction' not in reference or not mesh.is_volume:
        return dict(status='uncertain',reason='no measurable exposed reference or volume')
    lo,hi=reference['visible_z_fraction']
    H=mesh.extents[2]
    grid,base,pitch=occupancy(mesh,lo,hi)
    reach=reference['lateral_reach_fraction']*H/pitch
    center=(base[2]-mesh.bounds[0,2])/pitch
    r0=np.clip(reach*.31,.033*H/pitch,.066*H/pitch)
    trials=[]
    for s in (.9,1.,1.1):
        result=components(grid,s*r0,lo*H/pitch-center,hi*H/pitch-center,reach)
        for branch in result:
            branch['tip_mm']=(np.asarray(branch.pop('tip'))*pitch+base).round(3).tolist()
            branch['root_candidates_mm']=[(np.asarray(r)*pitch+base).round(3).tolist() for r in branch.pop('attachments')]
        trials.append(dict(probe_mm=round(float(s*r0*pitch),3),branches=result,
                        candidates=len(result),contacts=sum(len(o['root_candidates_mm']) for o in result)))
    counts=[r['candidates'] for r in trials]
    contacts=[r['contacts'] for r in trials]
    state='uncertain'
    if counts.count(1)>=2 and contacts.count(1)>=2:state='one_supported'
    if sum(k>1 for k in contacts)>=2:state='multiple_contacts'
    if sum(k>1 for k in counts)>=2:state='multiple_protrusions'
    return dict(status=state,branches=int(np.median(counts)),contacts=int(np.median(contacts)),
                pitch_mm=round(float(pitch),5),scales=trials)

def upright_stems(mesh,tracking):
    """Follow separate upper lobes at the rear of a four-legged subject until they join the rump."""
    if not mesh.is_volume or tracking.get('count')!=4:return dict(status='uncertain',stems=[])
    feet=np.array([r['center_xy_mm'] for r in tracking['soles']])
    center=feet[-2:].mean(axis=0)
    separation=float(np.linalg.norm(feet[2]-feet[3]))
    length=center[1]-feet[:2,1].mean()
    gate=center[1]-.34*length
    H=mesh.extents[2]
    step=H/240
    solid=as_solid(mesh)
    tracks=[]
    for level in range(239,78,-1):
        z=mesh.bounds[0,2]+step*level
        active=[r for r in tracks if r[-1][0]-level<=2]
        for p in sorted(solid.slice(float(z)).decompose(),key=lambda q:-q.area()):
            b=np.array(p.bounds()).reshape(2,2)
            if p.area()<.00019*H**2 or b[0,1]<gate or np.ptp(b,axis=0).max()>.60*separation:continue
            c=b.mean(0)
            options=[(np.linalg.norm(r[-1][2]-c),k) for k,r in enumerate(active)
                     if r[-1][0]>level and (r[-1][1]^p).area()>.1*min(r[-1][1].area(),p.area())]
            record=(level,p,c,b,float(z))
            if not options:tracks.append([record])
            else:active[min(options)[1]].append(record)
    stems=[]
    for r in tracks:
        if len(r)<6 or r[0][0]-r[-1][0]<6:continue
        areas=[a[1].area() for a in r]
        if np.median(areas)<.00045*H**2:continue
        axis=np.median([a[2] for a in r],axis=0)
        if np.linalg.norm(axis-center)>.57*separation:continue
        upper=np.vstack([a[3] for a in r[:max(3,round(len(r)*.80))]])
        points=np.vstack([a[3] for a in r])
        stems.append(dict(upper_extent=np.array([upper.min(0),upper.max(0)]).round(5).tolist(),xy_mm=axis.round(5).tolist(),top=float(r[0][-1]),base=float(r[-1][-1]),
             levels=len(r),extent=np.array([points.min(0),points.max(0)]).round(5).tolist(),
             median_area_mm2=round(float(np.median(areas)),5),offset_mm=round(float(abs(axis[0]-center[0])),6)))
    stems.sort(key=lambda t:t['offset_mm'])
    status='multiple_protrusions' if len(stems)>1 else 'one_supported' if stems else 'uncertain'
    return dict(status=status,stems=stems,paired_midline_mm=float(center[0]),hip_spacing_mm=separation)

def repairable_sprout(mesh,tracking):
    """Require one centered root and one demonstrably displaced duplicate, matching in size and height."""
    evidence=upright_stems(mesh,tracking)
    require(len(evidence['stems'])==2,'need precisely two raised rear stems')
    a,b=evidence['stems']
    span=evidence['hip_spacing_mm']
    require(a['offset_mm']<.13*span and b['offset_mm']>.23*span,'no unambiguous midline stem')
    require(.4<=a['median_area_mm2']/b['median_area_mm2']<=2.5 and
            abs(a['top']-b['top'])<.14*span and abs(a['base']-b['base'])<.18*span,'different anatomy, do not mirror')
    return evidence


def raised_plumes(mesh):
    """Trace distinctive posterior lobes down to a verified merge with the trunk.

    Valid for an upright, elevated plume with a visible air gap. A horizontal tail,
    a full-length fused tail or ambiguous ears require visual review instead.
    """
    if not mesh.is_volume or mesh.body_count!=1:return dict(status='uncertain',branches=[])
    solid=as_solid(mesh)
    z0=float(mesh.bounds[0,2])
    H=float(mesh.extents[2])
    step=H/180.
    active=[]
    found=[]
    for i in range(171,14,-1):
        z=z0+step*i
        pieces=sorted((p for p in solid.slice(z).decompose() if p.area()>.00025*H*H),key=lambda p:-p.area())
        if not pieces or pieces[0].area()<.017*H*H:
            active=[]
            continue
        main=pieces[0]
        origin=np.mean(np.array(main.bounds()).reshape(2,2),axis=0)
        next_rows=[]
        def overlap(x,y):return (x^y).area()/min(x.area(),y.area())
        used=set()
        for shape in pieces[1:]:
            bbox=np.array(shape.bounds()).reshape(2,2)
            xy=bbox.mean(0)
            if xy[1]-origin[1]<.075*H:continue
            match=[(overlap(r[-1][0],shape),k) for k,r in enumerate(active) if k not in used]
            score,k=max(match,default=(0,None))
            if score>.22:
                track=active[k]
                used.add(k)
            else:track=[]
            next_rows.append(track+[(shape,xy,i)])
        for k,track in enumerate(active):
            if k in used or len(track)<18 or track[0][2]<.40*180:continue
            tip,base=track[0],track[-1]
            size=max(r[0].area() for r in track)
            if size<.005*H**2 or base[2]>.65*180:continue
            joined=overlap(main,base[0])
            if joined<.45:continue
            found.append(dict(separate_levels=len(track),top_mm=round(z0+step*tip[2],4),
                        merge_height_mm=round(z,4),tip_xy_mm=tip[1].round(4).tolist(),
                        last_free_center_mm=base[1].round(4).tolist(),merge_overlap=round(joined,5),
                        peak_section_mm2=round(size,4)))
        active=next_rows
    status='one_supported' if len(found)==1 else 'multiple_protrusions' if len(found)>1 else 'uncertain'
    return dict(status=status,branches=found,step_mm=step,method='rear cross section continuity')
