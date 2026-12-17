"""Comparable, unmasked assembly views from the actual exported solids."""
from __future__ import annotations

from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter

from assembly_geometry import require
from revision_core import digest, identity, joints, read, save
from visible_surface import EMPTY, view, triangles


def posed(scene,record):
    mats=record['transforms']
    require(set(mats)==set(scene),'preview has an incomplete assembly')
    return np.concatenate([m.copy().apply_transform(mats[n]).triangles.astype('f')
                           for n,m in scene.items()])


def cameras(old,reference,selected):
    # Inspect where the original cut exposed most recessed reference rays.
    # Both columns see exactly the same unaltered world coordinates.
    result={}
    for n,item in reference['visible']['regions'].items():
        yaw=max(item['views'],key=lambda a:item['views'][a]['retreated'])
        parent=joints(old)[n]['parent']
        centre=np.array(item['center_mm']+[1.])
        mid=np.mean([np.array(row['pose']['transforms'][parent])@centre
                     for row in (reference,selected)],axis=0)
        result[n]=dict(yaw_deg=float(yaw),radius_mm=1.18*item['radius_mm'],
                       rest=centre[:3].tolist(),pose=mid[:3].tolist())
    return result


def clay(depth,px):
    """Orthographic depth normals with the same directional light in each panel."""
    inside=depth!=EMPTY
    sides=[]
    for ax in (0,1):
        left=depth-np.roll(depth,1,axis=ax)
        right=np.roll(depth,-1,axis=ax)-depth
        value=np.where(abs(left)<abs(right),left,right)
        value[np.abs(value)>10*px]=0
        sides.append(gaussian_filter(value/px,.95))
    dy,dx=sides
    light=(.76+.45*dx-.51*dy)/np.sqrt(1+dx**2+dy**2)
    ao=np.zeros_like(depth)
    for r in (3,11,36,72):
        # Count nearer surfaces at fixed image-space separations.
        for axis in (0,1):
            for k in (-r,r):
                occluder=np.roll(depth,k,axis)
                edge=slice(None,k) if k>0 else slice(k,None)
                if axis==0:occluder[edge,:]=EMPTY
                else:occluder[:,edge]=EMPTY
                ao+=np.clip((occluder-depth)/(px*r)-.16,0,1)/16
    lum=(115+123*np.clip(light,-.28,1.))*(1.-.69*ao)
    rgb=lum[:,:,None]*np.array([.973,1,1.017])
    rgb[~inside]=[32,45,51]
    return Image.fromarray(np.clip(rgb[::-1],0,255).astype('uint8'))


def chart(d,originals,scene,old,before,after):
    setup=cameras(old,before,after)
    cell=428
    width=1824
    height=218+len(setup)*(cell+88)+60
    canvas=Image.new('RGB',(width,height),'#f5f5f1')
    draw=ImageDraw.Draw(canvas)
    font=next((p for p in ('/System/Library/Fonts/STHeiti Medium.ttc',
               '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc') if Path(p).is_file()),None)
    def label(x,y,zh,en,size=26,color='#243744',anchor='lt'):
        face=ImageFont.truetype(font,size) if font else ImageFont.load_default(size=size)
        draw.text((x,y),zh if font else en,font=face,fill=color,anchor=anchor)
    label(44,39,'装配近看   /   原位与目标动作','Assembly   /   Rest and target',46)
    label(width-45,48,'CODE TO PRINT    /    4.5','CODE TO PRINT    /    4.5',26,'#536875','rt')
    label(45,109,'同一行使用同一方向、比例和光照。所有零件按导出的装配位置显示。',
          'Common camera, scale and lighting per row. Actual assembled meshes.',26,'#526673')
    for i,(cn,en) in enumerate([('原切口 · 原位','Reference / Rest'),('新切口 · 原位','Revised / Rest'),
                               ('原切口 · 动作','Reference / Pose'),('新切口 · 动作','Revised / Pose')]):
        x=39+i*438+(12 if i>1 else 0)
        label(x+cell//2,179,cn,en,30,'#007164' if i%2 else '#243744','mt')
    panels=[triangles(originals),triangles(scene),posed(originals,before['pose']),posed(scene,after['pose'])]
    for i,(n,v) in enumerate(setup.items()):
        y=220+i*(cell+88)
        name={'head':'颈部','upper_arm_neg_x':'活动肩 −X','upper_arm_pos_x':'活动肩 +X'}.get(n,n)
        label(44,y+10,name+'   /   '+n,n,26)
        yaw=v['yaw_deg']
        label(width-44,y+10,f'方位 {yaw:g}°　·　视野宽度 {v["radius_mm"]*2:.1f} mm',
              f'Azimuth {yaw:g} deg    /    Width {v["radius_mm"]*2:.1f} mm',24,'#526673','rt')
        px=2*v['radius_mm']/(cell*2)
        for k,t in enumerate(panels):
            center=np.asarray(v['rest' if k<2 else 'pose'])
            depth=view(t,center,v['radius_mm'],px,yaw)
            pic=clay(depth,px).resize((cell,cell),Image.Resampling.LANCZOS)
            canvas.paste(pic,(39+k*438+(12 if k>1 else 0),y+56))
    label(44,height-48,'以原切口后退采样点最多的方向检查接缝。动作视图只用于目检。','View selected by maximum reference retreat count. Pose views are qualitative.',23,'#526673')
    canvas.save(d/'appearance.png')
    save(d/'appearance.json',dict(cameras=setup,sha256=digest(d/'appearance.png'),
         rig_sha256=identity([v['pose']['transforms']for v in (before,after)]),
         meshes_sha256=identity([after['reuse']['before'],after['reuse']['after']])))


def verify(d,data,before,after):
    record=read(d/'appearance.json')
    require(record['sha256']==digest(d/'appearance.png') and
            record['cameras']==cameras(data,before,after) and
            record['rig_sha256']==identity([v['pose']['transforms']for v in (before,after)]) and
            record['meshes_sha256']==identity([after['reuse']['before'],after['reuse']['after']]),
            'preview is stale or uses different cameras, parts or transforms')
