"""Select a landmark family using actual sections and floor topology. Units are mm."""
from __future__ import annotations
import numpy as np
from scipy.signal import find_peaks
from scipy.ndimage import gaussian_filter1d
import trimesh as tm
from ground import master_track
from assembly_geometry import require

def classify(rows,height,feet,span):
    """Find the valley immediately below a substantial upper lobe, wherever it is."""
    H=height
    total=len(rows)-1
    area=np.array([r[0].area/H**2 if r else 0. for r in rows])
    width=np.array([r[0].size[0]/H if r else 0. for r in rows])
    smooth=gaussian_filter1d(area,.8)
    peaks=find_peaks(smooth,prominence=.0025)[0]
    peaks=[int(j) for j in peaks if .25*total<j<.95*total]
    family='unclassified'
    upper=None
    if feet==4:
        family='quadruped'
        if peaks:
            trunk=max(peaks,key=lambda i:smooth[i])
            above=[i for i in peaks if i>trunk+.08*total]
            if above:upper=max(above,key=lambda i:smooth[i])
    elif feet==2:
        largest=max(peaks,key=lambda i:smooth[i]) if peaks else None
        if (largest is not None and width[largest]>.375 and smooth[largest]>.063
            and np.median(area[1:round(.09*total)])>.018):
            family='short-limbed'
            upper=largest
        elif np.count_nonzero([len(r)==2 for r in rows[1:round(.45*total)]])>=.10*total:
            family='upright'
            upper=max(peaks) if peaks else None
    out=dict(family=family,foot_count=feet,span_mm=np.round(span,4).tolist(),
             primary_peak=None if upper is None else round(upper/total,5),
             neck_candidates=[],reason='no verified under-head valley')
    if upper is None:return out
    out.update(peak_area_mm2=round(float(area[upper]*H**2),4),peak_width_mm=round(float(width[upper]*H),4))
    floor=round(.105*total)
    valleys=find_peaks(-smooth,prominence=max(.00035,.015*smooth[upper]))[0]
    for j in sorted(map(int,valleys),reverse=True):
        if not max(10,floor)<j<upper-.035*total or area[j]<=.002:continue
        # Require stock above and below, then follow the same connected component.
        if max(smooth[max(0,j-30):j])<1.05*smooth[j] or smooth[upper]<1.18*smooth[j]:continue
        if family=='quadruped' and j<=trunk:continue
        if family=='short-limbed' and j<upper*.44:continue
        if family=='upright' and j<upper*.65:continue
        if not rows[j] or not rows[upper]:continue
        center=rows[j][0].center
        if np.linalg.norm(center[:2]-rows[upper][0].uv)>.17*H:continue
        out['neck_candidates'].append(dict(index=j,fraction=round(j/total,5),point_mm=center.round(5).tolist(),
               area_mm2=round(float(area[j]*H**2),4)))
        out['reason']='paired section expansion below primary upper lobe'
        # Do not look through a face into a different body part when this candidate fails.
        break
    return out

def survey(solid,rows=None,mesh=None):
    from assembly_landmarks import sections
    lo,hi=np.array(solid.bounding_box()).reshape(2,3)
    H=hi[2]-lo[2]
    require(H>1e-4 and np.isfinite(H),'invalid figure height')
    if mesh is None:
        m=solid.to_mesh64()
        mesh=tm.Trimesh(m.vert_properties[:,:3],m.tri_verts,process=False)
    if rows is None:rows=sections(solid,np.eye(3),np.linspace(lo[2],hi[2],201),.00035*H**2)
    _,support=master_track(mesh)
    profile=classify(rows,H,support['count'],hi-lo)
    profile['tracking']=support
    from ground import bearing_surface
    profile['support_polygon']=bearing_surface(mesh)
    return profile

def regional_neck(rows,profile,H):
    from assembly_landmarks import measure
    results=[]
    for choice in profile['neck_candidates']:
        j=choice['index']
        for i in range(j-2,j+3):
            if not rows[i]:continue
            sec=rows[i][0]
            hit=measure(rows,i,sec,np.eye(3),'neck',H,.08*abs(j-i))
            if hit is None:continue
            # For a large head the seam's perimeter is meaningful relative to the head,
            # not as a penalty relative to the entire figure height.
            compact=4*np.pi*sec.area/max(1e-6,hit.perimeter**2)
            gain=1-sec.area/profile['peak_area_mm2']
            hit.score=float(.70*hit.lip+.55*gain+.4*compact+.5*hit.recess-.10*abs(j-i))
            hit.family=profile['family']
            hit.peak_width=profile['peak_width_mm']
            results.append(hit)
    return sorted(results,key=lambda x:-x.score)

def policy(profile,observed=None):
    family=profile['family']
    declared=observed.get('form') if observed else None
    if declared=='other':
        # The presence of two pads alone is not proof of human anatomy. Check
        # the uncut shape and its ground contact without creating a humanoid rig.
        area=profile.get('support_polygon',{})
        ok=area.get('status')=='within' and area.get('broad_connected')
        return dict(goals=['appearance'],family='supported-body' if ok else 'other',declared=declared,
                    review=not ok,reason='broad support patch, no isolated limb claim' if ok else
                    'unknown limb topology, review geometric support',stance='stand',regions=[])
    mismatch=bool(declared and declared!=family)
    if mismatch or family=='unclassified':
        return dict(goals=['appearance'],family=family,declared=declared,review=True,
                    reason='no confident anatomy agreement',stance='stand',regions=[])
    if family=='upright':
        return dict(goals=['appearance','fixed','motion'],family=family,declared=declared,review=False,
                    reason='paired limbs and upright trunk',stance='biped',regions=['adaptive'])
    can_split=bool(profile['neck_candidates'])
    return dict(goals=['appearance']+(['fixed','motion'] if can_split else []),family=family,declared=declared,
                reason=profile['reason'],review=False,stance='quadruped' if family=='quadruped' else 'biped',
                regions=['neck'] if can_split else [])


def neck_planes(source,rows,profile,H):
    """Allow a sloping neck under a muzzle to clear the beard while retaining back and tail."""
    from assembly_landmarks import sections,measure,nearest
    hits=regional_neck(rows,profile,H)
    if profile['family']=='quadruped' and profile['neck_candidates']:
        j=profile['neck_candidates'][0]['index']
        pivot=rows[j][0].center
        neck=rows[j][0]
        # Infer front from which paw pair the upper lobe is closest to.
        mid=np.mean([q['center_xy_mm'] for q in profile['tracking']['soles']],axis=0)
        toward=pivot[:2]-mid
        if np.linalg.norm(toward)<.08*H:return []
        y=toward/np.linalg.norm(toward)
        lateral=np.r_[-y[1],y[0],0.]
        edge=np.r_[y,0.]
        for tilt in (12,24,36,48):
            a=np.radians(tilt)
            normal=edge*np.sin(a)+np.array([0.,0.,np.cos(a)])
            basis=np.array([lateral,np.cross(normal,lateral),normal])
            levels=normal@pivot+np.arange(-18,19)*(H/200)
            planes=sections(source,basis,levels,.00035*H**2)
            for i in range(10,27):
                if not planes[i]:continue
                sec=min(planes[i],key=lambda s:np.linalg.norm(s.center-pivot))
                if (np.linalg.norm(sec.center-pivot)>.095*H or
                        not .5*neck.area<sec.area<1.45*neck.area):continue
                cand=measure(planes,i,sec,basis,'neck',H,abs(i-18)/32)
                if cand is not None:
                    cand.family='quadruped'
                    cand.peak_width=profile['peak_width_mm']
                    cand.score+=.55*(1-min(1,abs(tilt-30)/48))
                    hits.append(cand)
    return sorted(hits,key=lambda h:-h.score)


def experiments(route):
    """One upper swivel only when neck stock can be isolated. Retain the regular full search for bipeds."""
    if route.get('regions')==['neck']:
        return {'Pivot':dict(regions=['neck'],preferences=dict(required={'head':'swivel'},
                        targets={'head':{'Z':[-60,60]}},allow_hardware=False))}
    return None
