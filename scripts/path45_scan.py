"""Read Studio extrusion lines and arcs in the actual project coordinate system.

Distances are geometric estimates at nominal bead widths, not a measurement of
adhesion, sag, extrusion compensation or spring force on the user's machine.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import tempfile
from xml.etree import ElementTree as ET
import zipfile

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

import a1_project as ap
from assembly_geometry import require
from path_evidence import excavate, arrays
from path45 import _files, _project, _status
from revision_core import digest
from slice_check import scalar


def _r(x):
    return round(float(x),5)


def _painted(raw):
    tri=raw.split(b'<triangle ')[1:]
    return np.fromiter((b'paint_supports="8"' in x for x in tri),bool,count=len(tri))


def _bind(path,rows,sockets,work,gcode_sha):
    """Reject another plate's labels, geometry, transform, blockers or toolpath."""
    sliced=work/'check.3mf'
    targets={}
    for s in sockets:
        targets.setdefault(s.name,[]).append(s)
    with zipfile.ZipFile(sliced) as z,zipfile.ZipFile(path) as source:
        with z.open('Metadata/plate_1.gcode') as f:
            require(hashlib.file_digest(f,'sha256').hexdigest()==gcode_sha,
                    'the G-code differs from its sliced archive')
        m=ET.fromstring(z.read(ap.SET))
        ids={ap.components(e)['object_id']:int(ap.components(e)['identify_id'])
             for e in m.findall('plate/model_instance')}
        lookup={ap.components(e)['name']:e.get('id') for e in m.findall('object')}
        labels={n:ids[i] for n,i in lookup.items()}
        require(rows.keys()==labels.keys() and len(rows)==len(set(labels.values()))==len(ids),
                'slice labels do not match the supplied plate')
        a,b=_files(source),_files(z)
        for n,sites in targets.items():
            mask=_painted(source.read(a[rows[n]['id']]))
            require(np.array_equal(mask,_painted(z.read(b[lookup[n]]))),f'{n}: paint lost during slicing')
            for site in sites:
                indices=site.blockers(rows[n]['mesh'])
                require(indices.any() and mask[indices].all(),f'{n}: missing cavity support blocker')
    reread,_,_=ap.load_plate(sliced)
    for n,r in rows.items():
        q=reread[n]
        x=r['mesh']; y=q['mesh']
        require(np.array_equal(x.faces,y.faces) and x.vertices.shape==y.vertices.shape and
                np.max(abs((x.vertices+r['translation'])-(y.vertices+q['translation'])))<.0001,
                f'{n}: Studio geometry/placement changed')
    return labels


def _layer_check(p,lab,rows,cfg,labels):
    result={}
    require(set(np.unique(lab[p[:,7]==0]))==set(labels.values()),'missing or unknown model deposits')
    first=float(scalar(cfg['initial_layer_print_height']))
    for n,r in rows.items():
        a=p[(lab==labels[n])&(p[:,7]==0)]
        z=np.unique(np.round(a[:,4].astype(float),4))
        dz=float(r['options'].get('layer_height',cfg['layer_height']))
        require(len(z)>1 and abs(z[0]-first)<.001 and abs(np.diff(z)-dz).max()<.001,
                f'{n}: sliced layer spacing differs from project')
        bounds=r['mesh'].bounds+r['translation']
        xy=a[:,:4].reshape(-1,2)
        err=np.max(abs(np.array([xy.min(0),xy.max(0)])-bounds[:,:2]))
        require(err<2.5 and abs(z[-1]-bounds[1,2])<max(.4,2*dz),f'{n}: deposit bounds differ')
        result[n]=dict(label=labels[n],layers=len(z),step_mm=dz,first_mm=_r(z[0]),last_mm=_r(z[-1]))
    return result


def _distance(a):
    """Smallest radius reached by each full, non-zero-length extrusion bead."""
    u=a[:,:2]; d=a[:,2:4]-u
    q=np.clip(-np.sum(u*d,1)/np.maximum(np.sum(d*d,1),1.e-16),0,1)
    return np.linalg.norm(u+q[:,None]*d,axis=1)-a[:,6]/2


def _local(p,lab,label,s,origin):
    # Include all support paths, even when a support tower has another ID.
    # An extended straight bridge can have both endpoints outside the bore.
    rad=s.radius+3*s.nozzle
    h=s.depth+3*s.nozzle
    if not s.upright:rad+=h
    i=np.searchsorted(p[:,4],origin[2]+h+rad)
    paths=p[:i]; labels=lab[:i]
    ok=(paths[:,7]==1)|((labels==label)&(paths[:,7]==0))
    if s.axial_probe:ok |= paths[:,7]==2
    if not s.upright:ok &= paths[:,4]>=origin[2]-rad
    x,y=origin[:2]
    ok &= (np.maximum(paths[:,0],paths[:,2])>=x-rad)&(np.minimum(paths[:,0],paths[:,2])<=x+rad)
    ok &= (np.maximum(paths[:,1],paths[:,3])>=y-rad)&(np.minimum(paths[:,1],paths[:,3])<=y+rad)
    a=paths[ok].astype(float)
    a[:,:4]-=np.tile(origin[:2],2)
    a[:,4]=np.round(a[:,4],5)
    if s.upright:
        a=a[(a[:,4]<=origin[2]+h)&(_distance(a)<=rad)]
        a[:,:4]=np.einsum('ij,jk->ik',a[:,:4].reshape(-1,2),s.axes[:2,:2]).reshape(-1,4)
    return a


def _samples(a,step):
    d=a[:,2:4]-a[:,:2]
    count=np.maximum(1,np.ceil(np.linalg.norm(d,axis=1)/step).astype(int))
    j=np.repeat(np.arange(len(a)),count)
    fraction=(np.arange(len(j))-(np.cumsum(count)-count)[j]+.5)/count[j]
    return a[j,:2]+d[j]*fraction[:,None],a[j,6]/2,j


def _oblique_dowel(a,s,origin,flags):
    """Measure a round blind bore in its own frame, independent of bed angle.

    Project the printed bead's radius and half-layer onto each inward normal.
    Subdivide long extrusion moves before measuring so a crossing cannot hide
    behind endpoints that are both outside the cavity.
    """
    w=s.nozzle
    reach=float(s.joint['pin_length_mm'])/2
    limit=float(s.fit.get('diameters_mm',{}).get('A',s.joint['diameter_mm']))/2
    v=s.axes[:,2]
    horizontal=np.linalg.norm(v[:2])
    # Reduce large neighbourhoods before sub-stepping sloping beads.
    near=(_distance(a)<s.radius+s.depth*horizontal+2*w)
    a=a[near]
    xy,b,j=_samples(a,w/32)
    layer=a[j,5]/2
    q=np.column_stack((xy,a[j,4]-origin[2]-layer))
    pos=np.einsum('ij,jk->ik',q,s.axes)
    r=np.linalg.norm(pos[:,:2],axis=1)
    keep=(r<s.radius+2*w)&(pos[:,2]>-2*w)&(pos[:,2]<s.depth+2*w)
    pos,r,b,layer,kind=pos[keep],r[keep],b[keep],layer[keep],a[j[keep],7]
    unit=pos[:,:2]/np.maximum(r[:,None],1.e-10)
    normal=np.einsum('ij,kj->ik',unit,s.axes[:,:2])
    nz=normal[:,2]
    plane=np.linalg.norm(normal[:,:2],axis=1)
    radius=r-b*plane-layer*abs(nz)
    # z is the axial coordinate of the innermost bead surface.
    z=pos[:,2]+v[2]*(-np.sign(nz)*layer+b*nz/np.maximum(plane,1.e-10))
    ext=horizontal*b+abs(v[2])*layer
    start=pos[:,2]-ext
    end=pos[:,2]+ext
    non_model=(kind!=0)&(end>.001)&(start<s.depth)&(r-np.hypot(b,layer)<s.radius)
    if non_model.any():flags.append('support_or_brim_in_oblique_bore')
    corridor=(kind==0)&(z>=0)&(z<=reach)
    core=(kind==0)&(r<.7*s.bore)&(end>=0)
    floor=float(start[core].min()) if core.any() else None
    if floor is None or floor<reach or abs(floor-s.depth)>w/2:
        flags.append('missing_or_obstructed_oblique_floor')
    sectors=24
    bands=max(3,int(np.ceil(reach/(1.5*w))))
    polar=np.full((bands,sectors),np.inf)
    angle=np.arctan2(pos[corridor,1],pos[corridor,0])/(2*np.pi)
    az=np.floor(angle*sectors+.5).astype(int)%sectors
    at=np.minimum((z[corridor]/reach*bands).astype(int),bands-1)
    np.minimum.at(polar,(at,az),radius[corridor])
    missing=int(np.isinf(polar).sum())
    if missing or polar.max()>s.bore+w/2:
        flags.append('missing_oblique_wall')
    # Require positive clearance for the initial round pin. Tighter trial
    # grades are alternatives and are never certified as force-free fits.
    if polar.min()<max(limit,s.bore-w/2):
        flags.append('obstructed_oblique_bore')
    def finite(x):
        return _r(x) if np.isfinite(x) else None
    return dict(section_check='axial_dowel',sampling_step_mm=_r(w/32),tested_depth_mm=_r(reach),
        nominal_pin_radius_mm=_r(limit),min_open_radius_mm=finite(polar.min()),
        min_clearance_mm=finite(polar.min()-limit),axial_floor_mm=finite(floor) if floor is not None else None,
        axial_bands=bands,sectors=sectors,missing_cells=missing,
        band_min_radii_mm=list(map(finite,polar.min(axis=1))),
        sector_min_radii_mm=list(map(finite,polar.min(axis=0))),
        nearby_support_samples=int(non_model.sum()))


def _inclined(a,s,origin):
    # XY sliced cross-sections are not axial sections in this orientation.
    # Do a conservative sample of supports only. Do not certify this socket.
    support=a[a[:,7]==1]
    xy,w,j=_samples(support,s.nozzle/12)
    q=np.c_[xy,support[j,4]-support[j,5]/2-origin[2]]
    xyz=np.einsum('ij,jk->ik',q,s.axes)
    r=np.linalg.norm(xyz[:,:2],axis=1)
    half=np.hypot(w,support[j,5]/2)
    near=(r-half<s.radius)&(xyz[:,2]+half>0)&(xyz[:,2]-half<s.depth)
    return dict(nearby_support_samples=int(near.sum()),section_check='non_vertical_review')


def _mask(segments,grid):
    """Rasterize local capsules only. The grid is a measuring instrument."""
    a=np.zeros((len(grid),len(grid)),bool)
    for x,y,u,v,_,_,w,_ in segments:
        r=w/2
        i,j,k,l=np.searchsorted(grid,[min(x,u)-r,max(x,u)+r+1.e-7,
                                       min(y,v)-r,max(y,v)+r+1.e-7])
        if i>=j or k>=l:continue
        px=grid[None,i:j]-x; py=grid[k:l,None]-y
        dx=u-x; dy=v-y
        t=np.clip((px*dx+py*dy)/max(dx*dx+dy*dy,1.e-16),0,1)
        a[k:l,i:j]|=(px-t*dx)**2+(py-t*dy)**2<=r*r
    return a


def _petals(a,s,first,mouth,layer,flags):
    """Measure the landings, support contact, release gap and extraction path."""
    w=s.nozzle
    pitch=w/16
    n=int(np.ceil((s.radius+2*w)/pitch))
    grid=pitch*np.arange(-n,n+1)
    radial=np.hypot(grid[None,:],grid[:,None])
    z=a[:,4]; sup=a[:,7]==1
    lower=(z<first-.001)&(_distance(a)<s.radius)
    support_layers=np.unique(z[lower&sup])
    high=float(support_layers[-1]) if len(support_layers) else 0.
    bed=bool(abs(first-layer)<.001)
    gap=first-layer-high
    if abs(first-layer-mouth)>max(.001,layer*.65):
        flags.append('lip_layer_missing')
    if not bed and (not high or gap<0 or gap>w):
        flags.append('unsupported_or_fused_lip')
    first_mask=_mask(a[(z==first)&~sup],grid)
    islands,total=ndi.label(first_mask&(radial<(s.sleeve+s.radius)/2))
    contact=_mask(a[(z==high)&sup],grid) if high else np.full_like(first_mask,bed)
    dist=ndi.distance_transform_edt(~contact)*pitch
    pieces=[]
    for i in range(1,total+1):
        region=islands==i
        area=region.sum()*pitch**2
        if area<w*w/4:continue
        ratio=float(np.count_nonzero(region&contact)/region.sum())
        d=float(dist[region].max()) if contact.any() else None
        if ratio<.50 or d is None or d>w:flags.append('insufficient_petal_coverage')
        pieces.append(dict(area_mm2=_r(area),coverage_pct=_r(100*ratio),
                           max_uncovered_distance_mm=_r(d) if d is not None else None))
    if len(pieces)!=s.joint['petal_count']:flags.append('lost_or_joined_petals')
    # A retained support must not lock behind a narrower outer neck.
    # Accumulate the XY swept area encountered when pulling it straight out.
    min_clearance=None
    occupied=np.zeros_like(first_mask)
    last=None
    for h in np.unique(z[(z<first-.001)]):
        if np.any((z==h)&~sup):
            occupied|=_mask(a[(z==h)&~sup],grid)
        if h not in support_layers:continue
        slab=_mask(a[(z==h)&sup],grid)
        labels,_=ndi.label(slab)
        ids=np.unique(labels[slab&(radial<s.radius)])
        if not len(ids):continue
        section=np.isin(labels,ids)
        if last is not None and any(not (last&(labels==i)).any() for i in ids):
            flags.append('unanchored_support')
        if occupied.any():
            clearance=float(ndi.distance_transform_edt(~occupied)[section].min())*pitch
            min_clearance=min(clearance,min_clearance) if min_clearance is not None else clearance
        last=section
    if min_clearance is not None and min_clearance<w/4:
        flags.append('support_extraction_clearance')
    return dict(first_layer_z_mm=_r(first),bed_supported=bed,top_support_z_mm=_r(high) if high else None,
                support_gap_mm=_r(gap),raster_mm=_r(pitch),petals=pieces,
                min_extraction_clearance_mm=_r(min_clearance) if min_clearance is not None else None)


def _spring(model,s,mouth,layer,flags):
    """Sample every free layer of the printed tongue and both opposing lands."""
    q=s.fit; w=s.nozzle
    tip=q['tab_tip_mm']; cam=q['cam_x_mm']; length=q['tab_length_mm']
    back=q['tab_back_mm']; end=q['slot_back_mm']; half=q['tab_half_mm']
    # The decision boundary lies in the empty slot, not at the nominal wall.
    # A stray extrusion crossing the boundary creates a zero or negative gap.
    xy,width,j=_samples(model,w/20)
    level=model[j,4]
    x,y=xy.T
    tongue=(x>cam-w*.45)&(x<(back+end)/2)&(abs(y)<(half+q['slot_half_mm'])/2)
    rear=(x>back)&(x<end)&(abs(y)<half)
    closest=[]; pads=[[],[]]; missing=[]; gap=[]; section=[]; root=[]
    for h in np.unique(level):
        z=h-layer/2-mouth
        row=level==h
        if z<0:continue
        if z>=length:
            if z<length+w and (row&rear).any():root.append(_r(h))
            continue
        tab=row & tongue
        fixed=row & ~tongue
        if not tab.any() or not fixed.any():
            missing.append(_r(h))
            continue
        distances,idx=cKDTree(xy[fixed]).query(xy[tab])
        gap.append(float(np.min(distances-width[tab]-width[fixed][idx])))
        inner=float(np.min(x[tab]-width[tab]))
        closest.append((inner,_r(h)))
        section.append(float(np.max(x[tab]+width[tab])-inner))
        if z>q['cam_z_mm']*.9 and z<s.joint['socket_depth_mm']*.72:
            for values,side in zip(pads,(-1,1)):
                arc=fixed&(x<0)&(side*y>0)
                if arc.any():
                    radius=np.linalg.norm(xy[arc],axis=1)-width[arc]
                    values.append(float(radius.min()))
    if not closest or missing or not root:
        flags.append('missing_tab_or_root')
    if not closest:return dict(missing_layers=missing)
    minimum,h=min(closest)
    if min(gap)<w/2:flags.append('tab_back_or_side_gap')
    if min(section)<1.5*w:flags.append('thin_tab')
    if abs(closest[0][0]-tip)>w/2 or abs(minimum-cam)>w/3 or closest[0][0]-minimum<w/4:
        flags.append('missing_or_distorted_cam')
    if 'peg_flat_mm' in q and minimum>=q['peg_flat_mm']:flags.append('no_nominal_tab_contact')
    pad=[_r(np.median(v)) if v else None for v in pads]
    if 'socket_radius_mm' in q and 'pad_mm' in q:
        nominal=q['socket_radius_mm']-q['pad_mm']
        if any(v is None or abs(v-nominal)>w/4 for v in pad):
            flags.append('missing_or_distorted_lands')
    return dict(free_layers=len(closest),missing_layers=missing,
                first_root_connection_z_mm=root[0] if root else None,
                sampling_step_mm=_r(w/20),min_clearance_mm=_r(min(gap)),
                min_thickness_mm=_r(min(section)),tip_x_mm=_r(closest[0][0]),
                cam_x_mm=_r(minimum),cam_layer_z_mm=h,opposed_land_radii_mm=pad)


def _isolated_tab(p, site, origin, paths, dz, first, flags):
    """Reject a severed tongue, an early weld or auxiliary extrusion in its relief.

    The toolpath envelope remains an estimate. Model islands are measured separately
    from brim/skirt, which are never counted as the tongue or as permanent supports.
    """
    q=site.fit
    w=site.nozzle
    end=q['tab_length_mm']
    cut=np.searchsorted(p[:,4],origin[2]+end+dz*1.5)
    aux=p[:cut]
    aux=aux[(aux[:,7]==2)&(aux[:,4]>origin[2]+.001)].astype(float)
    if len(aux):
        aux[:,:4]-=np.tile(origin[:2],2)
        if (_distance(aux)<site.radius).any():flags.append('brim_in_tab_relief')
    pitch=w/20
    n=int(np.ceil((site.radius+w)/pitch))
    grid=pitch*np.arange(-n,n+1)
    # Mid-gap boundaries lie between the intended island and permanent socket wall.
    box=((grid[None,:]>q['cam_x_mm']-w*.7)&
         (grid[None,:]<(q['tab_back_mm']+q['slot_back_mm'])/2)&
         (np.abs(grid[:,None])<(q['tab_half_mm']+q['slot_half_mm'])/2))
    previous=None
    h=first
    while h-(first if previous is None else dz)/2 < origin[2]+end-1.e-6:
        row=paths[(abs(paths[:,4]-h)<.0001)&(paths[:,7]==0)]
        mask=_mask(row,grid)
        labels,_=ndi.label(mask)
        keys=np.unique(labels[mask&box])
        if len(keys)!=1:
            flags.append('missing_or_split_tab_island')
            return
        island=labels==keys[0]
        if (island&~box).any():
            flags.append('fused_tab_island')
            return
        if previous is not None and (previous&island).sum()<.50*min(previous.sum(),island.sum()):
            flags.append('disconnected_tab_layers')
            return
        previous=island
        h+=dz
    if previous is None:
        flags.append('no_free_tab_layers')
        return
    # A rear extrusion on its own cannot prove the root is bonded to both members.
    row=paths[(abs(paths[:,4]-h)<.0001)&(paths[:,7]==0)]
    labels,_=ndi.label(_mask(row,grid))
    landed=set(labels[previous])-{0}
    if not (landed&set(labels[~box])):
        flags.append('disconnected_tab_root')


def _socket(a,s,origin,layer,first_layer):
    flags=[]
    info=dict(**s.describe(),mouth_plate_mm=origin.tolist(),flags=flags)
    if not s.upright:
        if s.axial_probe:
            info.update(_oblique_dowel(a,s,origin,flags))
            return info
        flags.append('non_vertical_socket')
        info.update(_inclined(a,s,origin))
        return info
    w=s.nozzle
    mouth=origin[2]
    z=a[:,4]; support=a[:,7]==1; r=_distance(a)
    interior=(z>mouth+.001)&(z<=mouth+s.depth+layer)
    danger=interior&support&(r<s.radius)
    closest=r[interior&support]
    info.update(support_intrusion_z_mm=np.unique(z[danger]).tolist(),
                nearest_support_in_depth_mm=_r(closest.min()) if len(closest) else None)
    if danger.any():flags.append('support_in_cavity')
    lip=(s.sleeve+s.radius)/2 if s.kind=='ball' else s.bore+w
    model=a[~support]
    levels=np.unique(z[(~support)&(r<lip)&(z>mouth-.001)])
    if not len(levels):
        flags.append('no_socket_paths')
        return info
    if s.kind=='ball':
        first=levels[0]
        first_h=first_layer if abs(first-first_layer)<.001 else layer
        info['landing']=_petals(a,s,first,mouth,first_h,flags)
    if s.kind=='d_peg' and s.fit:
        info['spring']=_spring(model,s,mouth,layer,flags)
    # Use the toolpath's actual radial aperture through the insertion corridor.
    # Cavity and spring relief may have different depths.
    stop=(s.depth if 'roof_z_mm' in s.fit else s.joint['socket_depth_mm'])
    floor=mouth+stop
    zs=z[~support]; rs=r[~support]
    radii=[(_r(h),float(rs[zs==h].min())) for h in levels]
    open_rows=[(h,d) for h,d in radii if h<floor-layer and d>w/8]
    hit=next((h for h,d in radii if d<=w/8),None)
    info.update(closure_z_mm=hit,design_floor_z_mm=_r(floor),
                min_open_radius_mm=_r(min(d for _,d in open_rows)) if open_rows else None)
    if not open_rows:flags.append('no_open_cavity')
    if hit is None or hit<floor-layer or hit>floor+2*layer:
        flags.append('early_or_missing_closure')
    if hit is not None:
        span=next((2*d for h,d in reversed(radii) if h<hit),None)
        info['last_open_diameter_mm']=_r(span) if span is not None else None
        if span is None:flags.append('no_preclosure_path')
        elif 'flat_tip_mm' in s.fit:
            if span>s.fit['flat_tip_mm']+2*w:flags.append('wide_roof_closure')
            start=mouth+s.joint.get('center_offset_mm',0)+s.fit.get('roof_start_mm',0)
            # Look for unsupported inward jumps along the taper before closure.
            steps=[r0-r1 for (h0,r0),(h1,r1) in zip(radii,radii[1:]) if start<=h0<h1<hit]
            if steps:
                info['largest_inward_step_mm']=_r(max(steps))
                if max(steps)>w:flags.append('roof_overhang')
        else:
            # Expose all flat bridges. This scale-relative review threshold
            # screens large spans, it cannot predict sag for an unknown spool.
            info['bridge_review_above_mm']=_r(16*w)
            if span>16*w:flags.append('wide_flat_bridge')
    return info


def _pin(p,lab,label,row,nozzle):
    """Measure section spans and retained through-holes on loose graded pins."""
    model=p[(lab==label)&(p[:,7]==0)].astype(float)
    mesh=row['mesh']
    centre=mesh.bounds.mean(0)+row['translation']
    model[:,:4]-=np.tile(centre[:2],2)
    heights=np.unique(model[:,4])
    span=mesh.extents[:2]
    middle=model[model[:,4]==heights[len(heights)//2]]
    def envelope(a):
        xy=a[:,:4].reshape(-1,2)
        widths=np.repeat(a[:,6]/2,2)[:,None]
        return (xy+widths).max(0)-(xy-widths).min(0)
    # An oval pin has two cam lobes and a relieved centre. Match the
    # envelope of each half against its own STL half, not the centre waist.
    measured=envelope(middle)
    flags=[]; lobes=[]
    for side in (-1,1):
        half=model[(model[:,4]-centre[2])*side>=0]
        verts=mesh.vertices[(mesh.vertices[:,2]-mesh.bounds.mean(0)[2])*side>=0,:2]
        section=envelope(half)
        lobes.append([_r(x) for x in section])
        if max(abs(section-np.ptp(verts,axis=0)))>nozzle/2:flags.append('pin_size_drift')
    support=p[p[:,7]==1].astype(float)
    support[:,:4]-=np.tile(centre[:2],2)
    if np.any((_distance(support)<span.max()/2)&(support[:,4]<=heights[-1])):
        flags.append('support_in_loose_pin')
    # Through-holes are geometric facts, not assumptions about option names.
    tri=mesh.triangles-mesh.bounds.mean(0)
    cross=tri[(tri[:,:,2].max(1)>0)&(tri[:,:,2].min(1)<=0)]
    inner=np.linalg.norm(cross[:,:,:2],axis=2).min()
    hollow=bool(inner<span.min()/2-nozzle/2)
    if hollow and min(_distance(model))<nozzle/2:flags.append('blocked_pin_hole')
    return dict(hollow=hollow,half_spans_mm=lobes,midspan_mm=[_r(x) for x in measured],
                min_aperture_mm=_r(max(0.,min(_distance(model)))*2),flags=flags)


def scan(path,work,data,meshes,fit_report):
    rows,cfg,(sockets,pins,flags)=_project(path,data,meshes,fit_report)
    gcode=work/'plate_1.gcode'
    gcode_sha=digest(gcode)
    labels=_bind(path,rows,sockets,work,gcode_sha)
    first=float(scalar(cfg['initial_layer_print_height']))
    nozzle=float(scalar(cfg['nozzle_diameter']))
    targets=[]; loose={}; notes=[]
    with tempfile.TemporaryDirectory(prefix='ctp-paths-',dir=work) as tmp:
        evidence=excavate(gcode,Path(tmp),arc_error=nozzle/160)
        p,lab=arrays(Path(tmp))
        layers=_layer_check(p,lab,rows,cfg,labels)
        for site in sockets:
            n=site.name
            origin=site.mouth+rows[n]['translation']
            a=_local(p,lab,labels[n],site,origin)
            obs=_socket(a,site,origin,layers[n]['step_mm'],first)
            if site.upright and site.kind=='d_peg' and site.fit:
                _isolated_tab(p,site,origin,a,layers[n]['step_mm'],first,obs['flags'])
            obs['flags']=sorted(set(obs['flags']))
            flags.extend(f'{n}[{site.index}]: {k}' for k in obs['flags'])
            if 'bridge_review_above_mm' in obs:
                notes.append(f'{n}[{site.index}]: check flat bridge for sag on the first article')
            targets.append(obs)
        for n in sorted(pins):
            pin=loose[n]=_pin(p,lab,labels[n],rows[n],nozzle)
            flags.extend(f'{n}: {f}' for f in pin['flags'])
        del p,lab
    require(digest(gcode)==gcode_sha,'G-code changed during inspection')
    return dict(project_sha256=digest(path),gcode_sha256=gcode_sha,archive_sha256=digest(work/'check.3mf'),
                status=_status(targets or loose,flags),flags=flags,targets=targets,pins=loose,
                layers=layers,notes=notes,physical_verified=False,
                method='Relative positive extrusion, nominal bead sweep, all support labels, no wipe or brim. No material simulation.',
                extraction=evidence)
