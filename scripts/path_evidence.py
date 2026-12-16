"""Recover per-object deposition from Studio's sliced A1 relative-extrusion stream."""
from __future__ import annotations

from collections import Counter
from math import acos,atan2,ceil,cos,hypot,pi,sin
from pathlib import Path
import re
import struct

import numpy as np

from assembly_geometry import require
from revision_core import digest,save,local_frame,joints


def excavate(gcode,folder,arc_error=.012):
    """Produce fixed-width, read-only renderer buffers outside the distributable kit."""
    stream=gcode.read_text()
    pre,main=stream.split('; CHANGE_LAYER',1)
    require(pre.rfind('M83')>pre.rfind('M82'),'expected relative extrusion')
    main=main.split('; FEATURE: Custom',1)[0]
    main=re.sub(r'; SKIPPABLE_START.*?; SKIPPABLE_END','',main,flags=re.S)
    pattern=re.compile(r' ([XYZIJE])([-+0-9.]+)')
    record=struct.Struct('<8f').pack
    label=struct.Struct('<I').pack
    x=y=z=actualz=w=h=None
    feature=''
    wipe=False
    identity=0
    markers='; start printing object, unique label id:' in main
    counts=Counter()
    mismatch=0.
    with (folder/'paths.bin').open('wb') as f,(folder/'labels.bin').open('wb') as g:
        for line in main.splitlines():
            if line.startswith('; Z_HEIGHT: '):z=float(line[12:])
            elif line.startswith('; LAYER_HEIGHT: '):h=float(line[16:])
            elif line.startswith('; LINE_WIDTH: '):w=float(line[14:])
            elif not markers and line.startswith('; OBJECT_ID: '):identity=int(line.rsplit(':',1)[1])
            elif line.startswith('; start printing object, unique label id:'):
                identity=int(line.rsplit(':',1)[1])
            elif line.startswith('; stop printing object, unique label id:'):identity=0
            elif line.startswith('; FEATURE: '):feature=line[11:].strip()
            elif line.startswith('; WIPE_START'):wipe=True
            elif line.startswith('; WIPE_END'):wipe=False
            elif line.startswith(('M82','G91')):raise ValueError('unsupported positioning mode')
            elif line.startswith(('G1 ','G2 ','G3 ','G0 ')):
                args={k:float(v)for k,v in pattern.findall(line.split(';',1)[0])}
                x0,y0=x,y
                x=args.get('X',x)
                y=args.get('Y',y)
                actualz=args.get('Z',actualz)
                if wipe or args.get('E',0)<=0 or x0 is None or y0 is None:continue
                if x==x0 and y==y0 and 'I' not in args:continue
                require(feature and h and w and h>0 and w>0 and z and actualz, 'unknown extrusion profile')
                mismatch=max(mismatch,abs(z-actualz))
                kind=1 if feature.startswith('Support') else 2 if feature in ('Brim','Skirt') else 0
                pts=[]
                if line[1] in ('2','3'):
                    i,j=args.get('I',0),args.get('J',0)
                    r=hypot(i,j)
                    require(r>0,'missing arc radius')
                    cx,cy=x0+i,y0+j
                    a,b=atan2(-j,-i),atan2(y-cy,x-cx)
                    sign=-1 if line[1]=='2' else 1
                    angle=((b-a)*sign)%(2*pi) or 2*pi
                    n=max(1,ceil(angle/(2*acos(max(-1.,1.-arc_error/r)))))
                    for k in range(1,n):
                        t=a+sign*k*angle/n
                        pts.append((cx+r*cos(t),cy+r*sin(t)))
                    counts['arcs']+=1
                pts.append((x,y))
                for xx,yy in pts:
                    if hypot(xx-x0,yy-y0)>1e-7:
                        f.write(record(x0,y0,xx,yy,z,h,w,kind))
                        g.write(label(identity))
                        counts['segments']+=1
                    x0,y0=xx,yy
    require(counts['segments']>0 and mismatch<.001,'G-code Z changed outside layer events')
    return dict(counts=dict(counts),max_z_error_mm=mismatch,arc_chord_error_mm=arc_error,
                paths_sha256=digest(folder/'paths.bin'),labels_sha256=digest(folder/'labels.bin'))


def arrays(folder):
    p=np.memmap(folder/'paths.bin',mode='r',dtype='<f4').reshape(-1,8)
    lab=np.memmap(folder/'labels.bin',mode='r',dtype='<u4')
    require(len(p)==len(lab)>0 and np.isfinite(p).all() and (np.diff(p[:,4])>=0).all(),
            'invalid deposition stream')
    return p,lab


def layers(p,ids,native,labels):
    result={}
    require(set(native['parts'])==set(labels) and set(labels.values())==set(np.unique(ids[p[:,7]==0])),
            'plate labels do not match deposits')
    for name,info in native['parts'].items():
        obj=p[(ids==labels[name])&(p[:,7]==0)]
        levels=np.unique(np.round(obj[:,4].astype(float),4))
        counts=Counter(np.round(np.diff(levels),4).tolist())
        expected=info['layer_mm']
        lo,hi=info['bounds_mm']
        xy=obj[:,:4].reshape(-1,2)
        err=float(np.abs(np.array([xy.min(axis=0),xy.max(axis=0)])-np.array([lo[:2],hi[:2]])).max())
        require(len(levels)>1 and abs(levels[0]-.2)<.001 and
                set(counts)=={expected},f'{name}: actual object heights {counts}, expected {expected}')
        require(err<2.5 and abs(levels[-1]-hi[2])<max(.40,expected*2), f'{name}: deposit bounds inconsistent')
        result[name]=dict(label=labels[name],first_z_mm=float(levels[0]),last_z_mm=float(levels[-1]),
                    subsequent_intervals=counts[expected],step_mm=expected,segments=len(obj),
                    max_bounds_difference_mm=err)
    return result


def support_check(data,native,p,lab,labels):
    """Flag support centre lines near the actual pivot. A clean sample is not a removal guarantee."""
    out=[]
    for child,cut in joints(data).items():
        joint=cut['joints'][0]
        for side in ('parent','child'):
            part=cut[side]
            if part not in native['parts']:continue
            tr=np.array(data['parts'][part]['model_to_stl'])
            tr[:3,3]+=native['parts'][part]['stl_to_plate_mm']
            local=np.linalg.inv(tr@local_frame(cut))
            rad=joint['diameter_mm']/2
            # Include the label-independent support towers under each part.
            support=p[p[:,7]==1]
            q=np.c_[(support[:,:2]+support[:,2:4])*.5,support[:,4]-.5*support[:,5]]
            q=np.einsum('ij,kj->ki',local[:3,:3],q)+local[:3,3]
            axial=q[:,2]
            radial=np.linalg.norm(q[:,:2],axis=1)
            if joint['type']=='ball':
                region=(radial<rad+2.)&(axial<rad+1)&(axial> -rad-2)
                opening=region&(radial<rad)&(axial<=0.)
            else:
                region=(radial<rad+.8)&(axial>-.24)&(axial<joint['depth_mm'])
                opening=region&(radial<rad-.3)
            out.append(dict(joint=child,role=side,part=part,near=int(region.sum()),
                            in_core=int(opening.sum()),manual_check='required'))
    return out


def extract(work,folder,ev,native,assembly=None):
    require(ev['toolpath_sha256']==digest(work/'plate_1.gcode') and ev['source_sha256']==native['sha256'],
            'unrelated slice selected')
    obs=excavate(work/'plate_1.gcode',work)
    p,labels=arrays(work)
    obs.update(project_sha256=native['sha256'],toolpath_sha256=ev['toolpath_sha256'],
               layers=layers(p,labels,native,ev['labels']))
    if assembly is not None:
        obs['support_near_joints']=support_check(assembly,native,p,labels,ev['labels'])
    save(folder/'deposition.json',obs)
    return obs
