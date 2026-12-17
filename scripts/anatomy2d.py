"""Derive inspection boxes from the foreground. Measurements flag a review, never certify anatomy."""
import numpy as np
from PIL import Image
from scipy import ndimage as ndi
from assembly_geometry import require
from slice_check import read


def mask_file(f):
    with Image.open(f) as im:
        rgba=im.convert('RGBA')
        rgb=Image.new('RGB',im.size,'white')
        rgb.paste(rgba,mask=rgba.getchannel('A'))
        labels,k=ndi.label(np.any(np.asarray(rgb)<235,axis=2),np.ones((3,3)))
    require(k>0,'no subject to inspect')
    return labels==(np.bincount(labels.ravel())[1:].argmax()+1)


def regions(mask,form=None):
    y,x=np.where(mask)
    require(len(y)>0,'empty subject')
    m=mask[y.min():y.max()+1,x.min():x.max()+1]
    h,w=m.shape
    require(min(w,h)>=15,'subject too small for inspection')
    width=ndi.gaussian_filter1d(m.sum(1).astype(float)/h,max(1,h*.009))
    upper_peak=int(np.argmax(width[:int(.68*h)]))
    shaft=float(np.median(width[round(.72*h):round(.90*h)]))
    big_head=width[upper_peak]>.36 and width[upper_peak]>1.16*shaft
    short=form=='short-limbed' or (not form and big_head)
    quad=form=='quadruped'
    # Follow the broad upper lobe to its taper; allow for ears well above the face.
    start=min(.68,max(.38,upper_peak/h+.045))
    valley=round(start*h)+int(np.argmin(width[round(start*h):round(.80*h)]))
    neck=float(np.clip(valley/h,.48,.79))
    if quad:
        zones=[(-.01,-.02,1.01,.70),(-.02,.47,.55,1),(.45,.47,1.02,1),(0,.65,1,1)]
        labels=['HEAD / MUZZLE','LEFT PAWS / BODY','RIGHT PAWS / TAIL','CONTACTS']
    elif short:
        zones=[(-.015,-.02,1.015,min(.84,neck+.09)),(-.02,max(.27,neck-.2),.53,.952),
               (.47,max(.27,neck-.2),1.02,.952),(-.01,.715,1.01,1.02)]
        labels=['FACE / EARS','VIEWER LEFT PAW','VIEWER RIGHT PAW','FEET / LOW DETAILS']
    elif form=='other':
        zones=[(0,0,1,.54),(0,.22,.61,.9),(.39,.22,1,.9),(0,.58,1,1)]
        labels=['UPPER FEATURES','LEFT FEATURES','RIGHT FEATURES','CONTACTS']
    else:
        zones=[(.14,-.02,.86,.315),(-.02,.08,.57,.76),(.29,.10,1.02,.76),(-.02,.72,1.02,1.02)]
        labels=['HEAD / CREST','VIEWER LEFT ARM','RIGHT ARM / CHEST','FOOT CONTACTS']
    return dict(boxes=zones,labels=labels,upper_peak=upper_peak/h,upper_to_lower=width[upper_peak]/max(shaft,.001),taper=neck)


def normal(mask,n=420):
    y,x=np.where(mask)
    h=np.ptp(y)+1
    col=np.floor((np.arange(n*2)-n+.5)*h/n+.5*(x.min()+x.max()+1)).astype(int)
    row=np.floor((np.arange(n)+.5)*h/n+y.min()).astype(int)
    return mask[row[:,None],np.clip(col,0,mask.shape[1]-1)]&((col>=0)&(col<mask.shape[1]))


def score(a,b):
    a,b=normal(a),normal(b)
    return round(float((a&b).sum()/(a|b).sum()),5)


def sheet_audit(folder,hero,d):
    info=read(folder/'views_qa.json')
    paths=[folder/r['file'] for r in info['views']]
    require(len(paths)==4,'expect exactly four views')
    # Identical meshes can have symmetrical silhouettes. Exact repeated source
    # pixels between front and rear are a separate problem for textured subjects.
    from slice_check import digest
    hashes=[digest(f) for f in paths]
    parts=[mask_file(f) for f in paths]
    heights=[int(np.ptp(np.where(m)[0]))+1 for m in parts]
    a,b,c,e=parts
    metrics=dict(baseline=info['baseline_y_px'],height_px=heights,
         front_vs_back=score(a,c[:,::-1]),left_vs_right=score(b,e[:,::-1]),hero_vs_front=score(mask_file(hero),a))
    problems=[]
    if hashes[0]==hashes[2] and any(f['role'] in ('face','badge') for f in d['features']):
        problems.append('identical front and back images hide view-dependent features')
    if len(set(hashes))==1:problems.append('identical pixels in all views')
    if min(heights)/max(heights)<.935:problems.append('inconsistent scale')
    if min(metrics['front_vs_back'],metrics['left_vs_right'])<.72:problems.append('incompatible opposite silhouettes')
    if metrics['hero_vs_front']<.68:problems.append('subject or pose changed')
    from feature_contract import count
    if d['tail_profile']=='flat' and count(d,'tail')==1:
        metrics['tip']=flat_tip(parts,d['tail_side'])
        if metrics['tip']['status']=='conflict':problems.append('flat tip too broad in both profiles')
    return dict(metrics=metrics,blocking=problems,tail_review=any(f['role']=='tail' for f in d['features']),
                note='Aligned by height and center only. Check interiors, roots and side thickness even when IoU is high.')

def flat_tip(masks,side):
    """Estimate the lateral protrusion relative to the rear edge of the lower support.

    Only applies to a single, flattened, laterally exposed tail. Unreadable projections
    are explicitly deferred to the multi-angle review, not certified by this metric.
    """
    n=480
    ms=[normal(m,n) for m in masks]
    if side not in ('left','right'):return dict(status='not_visible')
    norm=[ms[0],ms[1],ms[2][:,::-1],ms[3][:,::-1]]
    if side=='left':
        for k in [0,2]:norm[k]=norm[k][:,::-1]
    def envelope(m):
        return np.where(m.any(1),2*n-1-m[:,::-1].argmax(axis=1),-1)
    def axial(m):
        edge=envelope(m)
        left=2*n-1-envelope(m[:,::-1])
        center=np.median((edge+left)[int(n*.08):int(n*.45)]/2)
        excess=edge-(2*center-left)
        mask=ndi.binary_closing(excess>.038*n,iterations=2)
        parts=[sl[0] for sl in ndi.find_objects(ndi.label(mask)[0])
            if sl[0].stop>.45*n and sl[0].stop-sl[0].start>=.018*n]
        if not parts:return None
        region=max(parts,key=lambda sl:float(excess[sl].sum()))
        return region,float(np.percentile(excess[region],92))
    front,back=axial(norm[0]),axial(norm[2])
    if front is None or back is None:return dict(status='uncertain',reason='lateral silhouette unclear')
    interval=slice(min(front[0].start,back[0].start),max(front[0].stop,back[0].stop))
    axial_width=(front[1]+back[1])/2
    ratios=[]
    for m in (norm[1],norm[3]):
        e=envelope(m)
        baseline=np.median(e[round(.924*n):round(.982*n)])
        ratios.append(round(float(max(0,np.percentile(e[interval],95)-baseline)/axial_width),4))
    ratio=float(np.mean(ratios))
    return dict(profile_to_frontal=ratios,visible_z_fraction=[round(1-interval.stop/n,5),round(1-interval.start/n,5)],
                lateral_reach_fraction=round(axial_width/n,5),
                status='conflict' if min(ratios)>.66 else 'uncertain' if max(ratios)>.66 else 'compatible',
                mean_ratio=round(ratio,5))
