"""Compare the first surface seen along identical rays. Never count internal void volume."""
from __future__ import annotations
import math
from pathlib import Path

import numpy as np
from PIL import Image,ImageDraw,ImageFont
from scipy.ndimage import gaussian_filter
from assembly_geometry import require
from revision_core import backend,joints

EMPTY=-1e5


def triangles(scene):
    return np.concatenate([m.triangles.astype(np.float32) for m in scene.values()])


def view(tri,center,radius,px,yaw):
    w=int(math.ceil(radius*2/px))
    require(2<=w<=3200,'unsupported inspection grid')
    valid=(tri[:,:,2].max(1)>=center[2]-radius)&(tri[:,:,2].min(1)<=center[2]+radius)
    s,c=math.sin(math.radians(yaw)),math.cos(math.radians(yaw))
    t=np.ascontiguousarray(np.einsum('ijk,kl->ijl',tri[valid]-center,
                         [[c/px,0,s],[s/px,0,-c],[0,1/px,0]]),dtype='f')
    require(np.isfinite(t).all() and (not t.size or np.abs(t).max()<1e8),'invalid depth input')
    t[:,:,:2]+=(w-1)*.5
    depth=np.full((w,w),EMPTY,'f')
    backend().rasterize(t.ctypes.data,len(t),depth.ctypes.data,w)
    return depth


def compare(master,candidate,radius,px,threshold):
    r=(np.arange(len(master),dtype='f')-(len(master)-1)*.5)*px
    mask=r[:,None]**2+r[None,:]**2+master**2<=radius**2
    missing=(candidate==EMPTY)&mask
    new=(master==EMPTY)&(candidate!=EMPTY)
    delta=master-candidate
    behind=mask&(delta>threshold)
    front=mask&(delta< -threshold)
    return dict(rays=int(mask.sum()),retreated=int(behind.sum()),holes=int(missing.sum()),
                forward=int(front.sum()),new_outline=int(new.sum()),
                low=int((mask&(delta>threshold*.5)).sum()),high=int((mask&(delta>threshold*2)).sum())), (mask,behind,front|new)


def evaluate(mother,assembled,reference,cfg,*,pitch=None,preview=False):
    px=pitch or cfg['pitch_mm']
    regions={}
    pictures={}
    for name,row in cfg['ball_joints'].items():
        center=np.asarray(joints(reference)[name]['joints'][0]['center_mm'])
        rad=row['region_mm']
        by_view={}
        for angle in cfg['views_deg']:
            a,b=[view(t,center,rad,px,angle) for t in (mother,assembled)]
            stats,masks=compare(a,b,rad,px,cfg['depth_mm'])
            if preview and angle==0:
                pictures[name]=(draw_view(a,(masks[0],False,False),px),draw_view(b,masks,px))
            by_view[str(angle)]=stats
        total={k:sum(row[k] for row in by_view.values()) for k in stats}
        rays=total['rays']
        require(rays>0,f'{name} is invisible in specified views')
        pct={k:round(total[k]*100/rays,5)for k in total if k!='rays'}
        pct['added']=round((total['forward']+total['new_outline'])*100/rays,5)
        regions[name]=dict(center_mm=center.tolist(),radius_mm=rad,views=by_view,
                           totals=total,percent=pct,
                           passed=pct['retreated']<=cfg['max_loss_pct'] and pct['added']<=cfg['max_add_pct'])
    return dict(pitch_mm=px,threshold_mm=cfg['depth_mm'],regions=regions,
                passed=all(v['passed']for v in regions.values())),pictures


def draw_view(depth,masks,px):
    inside,recess,extra=masks
    gy,gx=np.gradient(depth/px)
    q=gaussian_filter((.72+.42*gx+.53*gy)/(1+gx**2+gy**2)**.5,.85)
    lum=106+100*q+np.clip(depth*2,-20,24)
    rgb=lum[:,:,None]*np.array([.94,1.,1.035])
    rgb[depth==EMPTY]=[32,44,56]
    rgb[~inside]*=.72
    if isinstance(recess,np.ndarray):
        rgb[recess]=[245,86,41]
        rgb[extra]=[33,204,222]
    return Image.fromarray(np.clip(rgb[::-1],0,255).astype('uint8')).resize((438,438),Image.Resampling.LANCZOS)


def chart(file,names,old,new,ref,result):
    h=308+466*len(names)
    card=Image.new('RGB',(1776,h),'#f6f6f2')
    d=ImageDraw.Draw(card)
    fonts=['/System/Library/Fonts/STHeiti Medium.ttc','/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc']
    font=next((p for p in fonts if Path(p).is_file()),None)
    def title(x,y,cn,en,size=28,color='#172b39',anchor='lt'):
        face=ImageFont.truetype(font,size) if font else ImageFont.load_default(size=size)
        d.text((x,y),cn if font else en,font=face,fill=color,anchor=anchor)
    title(54,40,'分件前后，哪些地方偏离了原始造型？','Visible surface deviation',44)
    title(1720,55,'CODE TO PRINT   /   4.2','CODE TO PRINT   /   4.2',26,'#536379','rt')
    limit=result['threshold_mm']
    title(54,117,f'橙色为后退超过 {limit:.2f} mm 或透空，蓝色为超限前凸或新增轮廓。明亮区域为取样范围。',
          f'Orange = missing or recessed by >{limit:.2f} mm. Cyan = added or protruding.',27,'#455966')
    for k,(cn,en) in enumerate([('未切母模','Master'),('改动前','Prior'),('选定方案','Revised')]):
        title(572+458*k,180,cn,en,31,anchor='mt')
    for i,n in enumerate(names):
        y=237+i*466
        for k,pic in enumerate([old[n][0],old[n][1],new[n][1]]):
            card.paste(pic,(353+k*458,y))
        cn={'head':'颈部','upper_arm_neg_x':'活动肩','upper_arm_pos_x':'活动肩'}.get(n,n)
        title(48,y+45,cn,n,min(39,455//len(cn)))
        title(48,y+124,'各视角合并 · 后退','Recessed across views',24,'#4d6170')
        for j,rec in enumerate([ref,result]):
            v=rec['regions'][n]['percent']['retreated']
            title(48,y+187+j*68,('旧版','新版')[j]+f'   {v:.2f}%',('Old','New')[j]+f'   {v:.2f}%',32,('#bd451b','#006d62')[j])
        title(48,y+360,'取样半径  %g mm'%result['regions'][n]['radius_mm'],
              'R = %g mm'%result['regions'][n]['radius_mm'],25,'#4d6170')
    title(54,h-51,'图示为原位正视角。百分比按母模有效视线统计，仅用于比较可见外形。','Front view. Percent of local reference rays across all views.',25,'#4d6170')
    card.save(file)
