"""Schedule tracked nozzle macros and parked, tool-free layer lapses from one plate."""
from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from assembly_geometry import require
from revision_core import digest,save,identity
from path_evidence import arrays

CUTS=(0,78,156,337,424,613,674,780)
CAMERA_CUTS=(0,78,156,245,337,424,510,613,674,780)
VISIBLE=(0,1,3,5)
LAPSES=(2,4)


def _window(p,labels,fraction,lo,hi,count):
    """Find a single uninterrupted deposition run on one object near the desired height."""
    x,y=np.searchsorted(p[:,4],[lo,hi])
    z=p[:,4]
    x,y=int(x),int(y)
    require(y>x,'requested macro outside sliced height')
    q=p[x:y]
    split=np.flatnonzero((np.diff(labels[x:y])!=0)|(np.diff(q[:,4])!=0)|
                         (np.linalg.norm(q[:-1,2:4]-q[1:,:2],axis=1)>2))+1
    runs=np.r_[0,split,len(q)]
    candidates=[]
    for a,b in zip(runs,runs[1:]):
        if b-a<3 or labels[x+a]==0:continue
        length=np.linalg.norm(q[a:b,:2]-q[a:b,2:4],axis=1).sum()
        score=abs(z[x+a]-fraction)+.12*abs(np.log(max(length,1)/70))+(.55 if q[a,7]!=0 else 0)
        if length>8:candidates.append((float(score),x+a,x+b))
    require(candidates,'no continuous extrusion window in macro interval')
    _,a,b=min(candidates)
    return a,b


def timeline(p,labels):
    frames=[]
    def emit(x,y,z,n,t,shot):
        frames.append((len(frames),float(x),float(y),float(z),int(n),float(t),shot))
    def take(i,j,shot):
        count=CUTS[shot+1]-CUTS[shot]
        f=p[i:j]
        length=np.linalg.norm(f[:,2:4]-f[:,:2],axis=1)
        s=length.cumsum(dtype=np.float64)
        require(s[-1]>0,'empty take')
        for d in np.linspace(min(.0001,s[-1]/10),s[-1],count):
            ix=np.searchsorted(s,d)
            a=f[ix]
            t=1-(s[ix]-d)/length[ix]
            emit(*(a[:2]+t*(a[2:4]-a[:2])),a[4],i+ix+1,max(0.,min(1.,t)),shot)
    top=float(p[-1,4])
    take(*_window(p,labels,.2,.19,.21,78),0)
    take(*_window(p,labels,max(.5,top*.04),.25,top*.12,78),1)
    middle=_window(p,labels,top*.46,top*.34,top*.57,87)
    # Last run ends on the final printed object. Constrain both the layer and the label.
    last=len(p)-1
    while (last>len(p)-320 and last>1 and labels[last-1]==labels[-1] and
           p[last-1,4]==p[-1,4] and np.linalg.norm(p[last-1,2:4]-p[last,:2])<3):
        last-=1
    require(labels[-1]>0,'final extrusion lacks a part id')
    def lapse(stop,shot):
        start=frames[-1][4]
        total=CUTS[shot+1]-CUTS[shot]
        require(stop-start>total,'insufficient real toolpath for time-lapse')
        idx=np.flatnonzero(np.diff(p[start:stop,4])>0)+start+1
        ticks=idx[np.linspace(0,len(idx)-1,total).round().astype(int)] if len(idx)>=total else np.linspace(start+1,stop,total,dtype=int)
        for n in ticks:
            emit(-48.2,128,p[n-1,4]+.35,n,1.,shot)
    lapse(middle[0],2)
    take(*middle,3)
    lapse(last,4)
    take(last,len(p),5)
    def ease(x):
        x=min(1,max(0,x))
        return x*x*(3-2*x)
    _,x0,y0,z0,*_=frames[-1]
    for k in range(106):
        x=x0+(-48.2-x0)*ease((k-2)/21)
        y=y0+(128-y0)*ease((k-2)/19)+52*ease((k-28)/26)
        z=z0+1.2*ease(k/2)+max(46,152-z0)*ease((k-23)/36)
        emit(x,y,z,len(p),1.,6)
    return np.asarray(frames)


def verify_timeline(t,p,ids):
    require(t.shape==(780,7) and np.isfinite(t).all() and np.array_equal(t[:,0],np.arange(780)),
            'incomplete shot timeline')
    require(np.all(t[:,4]==np.round(t[:,4])) and np.all((t[:,5]>=0)&(t[:,5]<=1)) and
            t[:,4].min()>=1 and t[:,4].max()<=len(p) and np.min(np.diff(t[:,4]+t[:,5]))>=-1e-9,
            'backwards, skipped or invalid toolpath index')
    shots=[]
    for shot,(start,stop) in enumerate(zip(CUTS,CUTS[1:])):
        a=t[start:stop]
        require(np.all(a[:,6]==shot),'unexpected cut position')
        idx=a[:,4].astype(int)-1
        record=dict(first=start,frames=stop-start,shot=shot)
        if shot in VISIBLE:
            span=ids[idx[0]:idx[-1]+1]
            require(int(span[0])>0 and len(np.unique(span))==1,'visible head spans multiple objects')
            xy=p[idx,:2]+a[:,5:6]*(p[idx,2:4]-p[idx,:2])
            err=float(np.max(np.abs(a[:,1:4]-np.c_[xy,p[idx,4]])))
            require(err<.001 and np.ptp(a[:,1:3],axis=0).max()>.01,'nozzle is not following extrusion')
            record.update(mode='local_nozzle',label=int(span[0]),max_error_mm=err)
        elif shot in LAPSES:
            require(np.diff(idx).min()>0 and np.max(a[:,1])<0 and np.max(np.ptp(a[:,1:3],axis=0))<.001,
                    'toolhead must be hidden during whole-plate growth')
            record.update(mode='no_head_no_rail_no_cables',path_advance=int(idx[-1]-idx[0]))
        else:
            require(np.all(idx==len(p)-1) and np.all(a[:,5]==1) and
                    np.max(np.abs(t[start-1,1:4]-a[0,1:4]))<.001,'new extrusion while parking')
            record.update(mode='complete_only')
        shots.append(record)
    return shots


def lenses(t,native):
    bounds=np.array([x['bounds_mm']for x in native['parts'].values()])
    lo,hi=bounds[:,0].min(axis=0),bounds[:,1].max(axis=0)
    x,y,z=(lo+hi)*.5
    width=max(hi[0]-lo[0],(hi[1]-lo[1])*1.45,(hi[2]-lo[2])*1.5)
    span=max(200,width*1.27)
    def macro(n,az,el):
        coords=t[t[:,6]==n,1:4]
        l,h=coords.min(axis=0),coords.max(axis=0)
        scale=max(59.,(h[0]-l[0])*1.45,(h[2]-l[2])*2.3)
        return [az,el,(l[0]+h[0])*.5,127.,(l[2]+h[2])*.5+3.1,scale,scale*2.85,1.43]
    return [[18,14,144,109,12,576,801,5.9], macro(1,-16,7),
        [8,52,x,y,5,span,span*2.1,2.35],[6,39,x+width*.17,y,10,span*.67,span*1.65,2.],
        macro(3,13,10),[6,30,x-width*.19,y-7,z*.86,span*.69,span*1.7,2.6],
        [-3,29,x,y,z,span*1.12,span*2.2,3.3],macro(5,-8,9),
        [-6,54,x,y-52,z*.96,span*1.13,span*2.28,2.6]]


def prepare_camera(work,folder,src,ev):
    p,lab=arrays(work)
    require(digest(work/'paths.bin')==ev['paths_sha256'] and digest(work/'labels.bin')==ev['labels_sha256']
            and src['sha256']==ev['project_sha256'] and src['toolpath_sha256']==ev['toolpath_sha256'],
            'video is using another plate')
    t=timeline(p,lab)
    header='frame,x,y,z,count,frac,shot'
    np.savetxt(folder/'timeline.csv',t,delimiter=',',header=header,comments='',
               fmt=['%d','%.6f','%.6f','%.6f','%d','%.8f','%d'])
    t=np.loadtxt(folder/'timeline.csv',skiprows=1,delimiter=',')
    shots=verify_timeline(t,p,lab)
    lens=lenses(t,src)
    (work/'views.h').write_text('static constexpr float lens[9][8]={\n'+',\n'.join(
        '{'+','.join('%.7ff'%v for v in row)+'}'for row in lens)+'};\n')
    return dict(segments=len(p),shots=shots,plate=src['sha256'],gcode=src['toolpath_sha256'],
                paths=ev['paths_sha256'],labels=ev['labels_sha256'],cuts=list(CAMERA_CUTS),
                timeline=digest(folder/'timeline.csv'),lenses=lens)
