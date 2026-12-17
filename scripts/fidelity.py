"""Render and measure the actual geometry before manufacturing operations and after export."""
from __future__ import annotations
import numpy as np
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter as blur
from scipy.spatial.transform import Rotation
from assembly_geometry import require
from revision_core import backend
from slice_check import digest, save, read
from anatomy2d import mask_file, score, flat_tip
from visible_surface import EMPTY
from feature_contract import count

ANGLES={'front':(0,0),'left_facing':(90,0),'rear':(180,0),'right_facing':(-90,0),
        'rear_left':(135,10),'rear_right':(-135,10),'top':(0,90),'underside':(0,-90),
        'left_detail':(153,-22),'right_detail':(-153,-22),'front_left':(33,7),'front_right':(-33,7)}

def raster(tri,center,span,w,yaw,elev):
    m=Rotation.from_euler('ZX',[yaw,-elev],degrees=True).as_matrix()
    basis=m@np.array([[w/span,0,0],[0,0,-1],[0,w/span,0]])
    t=np.ascontiguousarray((tri-np.asarray(center,'f'))@basis.astype('f'))
    t[:,:,:2]+=(w-1)*.5
    require(np.isfinite(t).all() and np.max(abs(t))<1e8,'invalid projection')
    d=np.full((w,w),EMPTY,'f')
    backend().rasterize(t.ctypes.data,len(t),d.ctypes.data,w)
    return d[::-1]

def shade(d,span):
    # Orthographic surface gradients and screen-space shading. No texture or generated details.
    px=span/len(d)
    occupied=d>EMPTY
    diffs=[np.roll(d,j,axis=k)-d for k in (0,1) for j in (1,-1)]
    a,b,c,e=[np.where(abs(q)>7*px,0,q) for q in diffs]
    u=blur((c-e)/2/px,.65)
    v=blur((a-b)/2/px,.65)
    l=np.sqrt(1+u*u+v*v)
    light=np.maximum(0,(-u*.48-v*.64+.60)/l)
    occ=0.
    for scale,weight in [(.002,.11),(.006,.08),(.015,.065),(.035,.05),(.073,.03)]:
        r=max(1,round(scale*len(d)))
        for i,j in [(0,r),(r,0),(0,-r),(-r,0)]:
            delta=np.roll(d,(i,j),(0,1))-d
            occ+=weight*np.clip((delta+u*j*px+v*i*px)/l/(r*px),0,1)
    lum=(.54+.42*light+.09*(1-1/l)**2+.05*(1-light)**2)*(1-np.minimum(.69,occ))
    rgb=lum[:,:,None]*np.array([249,246,241],dtype='f')
    rgb[~occupied]=[29,35,46]
    return Image.fromarray(np.clip(rgb,0,255).astype('uint8'))

def panels(mesh,folder,form='other',resolution=768):
    folder.mkdir(parents=True,exist_ok=True)
    tri=mesh.triangles.astype('f')
    origin=mesh.bounds.mean(0)
    box=mesh.extents
    height=box[2]
    tile=400
    grid=Image.new('RGB',(tile*4,3*(tile+30)),(19,25,36))
    pen=ImageDraw.Draw(grid)
    font=ImageFont.load_default(size=16)
    masks={}
    for k,(name,angle) in enumerate(ANGLES.items()):
        center=origin.copy()
        rot=Rotation.from_euler('ZX',[angle[0],-angle[1]],degrees=True).as_matrix()
        ext=np.abs(np.einsum('ij,jk->ik',mesh.vertices-origin,rot[:,(0,2)])).max()
        span=2.13*ext
        if 'detail' in name:
            if form=='quadruped':
                center[1]+=box[1]*.30
                center[2]+=height*.04
                span=max(box[0]*1.1,height*.66)
            elif form=='upright':
                center[2]+=height*.23
                span=max(box[0],height*.56)
            else:
                center[2]-=height*.28
                span=max(box[0]*.85,height*.57)
        depth=raster(tri,center,span,resolution,*angle)
        if k<4:masks[name]=depth>EMPTY
        im=shade(depth,span)
        im.save(folder/(name+'.png'))
        x,y=k%4*tile,k//4*(tile+30)
        grid.paste(im.resize((tile,tile),Image.Resampling.LANCZOS),(x,y+30))
        pen.text((x+9,y+6),f'{k+1:02}   '+name.replace('_',' ').upper(),font=font,fill='#ACE5ED')
    grid.save(folder/'orthographic.png')
    return masks

def prepare(path,dest,d,views=None,*,final=False):
    from master_for_print import load_any_mesh,orient_and_scale
    mesh=load_any_mesh(path)
    if not final:mesh=orient_and_scale(mesh,path,180)
    masks=panels(mesh,dest/'views3d',d['form'])
    blockers=[]
    projections={}
    if views:
        ordered=read(views/'views_qa.json')['views']
        for i,(name,m) in enumerate(masks.items()):
            projections[name]=score(m,mask_file(views/ordered[i]['file']))
        if min(projections.values())<.60:
            blockers.append('projected outlines disagree with the approved views')
    if not mesh.is_volume or mesh.body_count!=1:
        if final:blockers.append('final surface is not a single printable volume')
    evidence={}
    if d['tail_profile']=='flat' and count(d,'tail')==1:
        from branches import flat_branches
        ref=flat_tip([mask_file(views/r['file']) for r in ordered] if views else list(masks.values()),d['tail_side'])
        evidence['flat_tip']=flat_tip(list(masks.values()),d['tail_side'])
        evidence['profile']=flat_branches(mesh,ref)
        if evidence['flat_tip']['status']=='conflict':blockers.append('broad tip also visible edge-on')
        if evidence['profile']['status']=='multiple_contacts':blockers.append('multiple contacts for one tail')
        if evidence['profile']['status']=='multiple_protrusions':blockers.append('multiple protrusions for one tail')
    from ground import master_track
    _,foot=master_track(mesh)
    if d['form']=='quadruped' and d['tail_profile']=='round' and count(d,'tail')==1:
        from branches import upright_stems
        evidence['vertical']=upright_stems(mesh,foot)
        if evidence['vertical']['status']=='multiple_protrusions':blockers.append('multiple protrusions for one tail')
    if d['tail_profile']=='plume' and count(d,'tail')==1:
        from branches import raised_plumes
        evidence['plume']=raised_plumes(mesh)
        if evidence['plume']['status']=='multiple_protrusions':blockers.append('multiple raised posterior plumes')
    report=dict(appendage=evidence,tracking=foot,sha256=digest(path),face_count=len(mesh.faces),watertight=bool(mesh.is_watertight),
        volume=bool(mesh.is_volume),components=int(mesh.body_count),view_angles=ANGLES,
        iou=projections,reference_height_mm=float(mesh.extents[2]),expected_roots=count(d,'tail'),
        blocking=blockers,note='Inspect actual rear obliques, underside and roots. Agreement of outlines cannot verify interior relief.')
    save(dest/'fidelity.json',report)
    return report



def compare_rest(master,assembly,size=768):
    """Check silhouette retention in one fixed world frame, never align or scale the two objects independently."""
    result={}
    center=master.bounds.mean(0).astype('f')
    a,b=master.triangles.astype('f'),assembly.triangles.astype('f')
    require(all(np.isfinite(t).all() for t in (a,b)),'invalid assembly')
    for name,(yaw,elev) in ANGLES.items():
        if 'detail' in name:continue
        rotation=Rotation.from_euler('ZX',[yaw,-elev],degrees=True).as_matrix()
        extent=max(float(np.abs(np.einsum('ij,jk->ik',m.vertices-center,rotation[:,(0,2)])).max()) for m in (master,assembly))
        masks=[raster(t,center,2.13*extent,size,yaw,elev)>EMPTY for t in (a,b)]
        one,two=masks
        union=int(np.count_nonzero(one|two))
        require(union>0 and one.any() and two.any(),'empty rest silhouette')
        iou=float(np.count_nonzero(one&two)/union)
        require(iou>=.90,'reassembled outline differs substantially from master in '+name)
        result[name]=dict(iou=round(iou,7),lost_pixels=int(np.count_nonzero(one&~two)),
              added_pixels=int(np.count_nonzero(two&~one)),mm_per_pixel=round(2.13*extent/size,7))
    return dict(views=result,min_iou=min(row['iou'] for row in result.values()),
                grid=size,alignment='same world coordinates, common scale')
