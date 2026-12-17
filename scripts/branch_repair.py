"""Guarded repair for one narrow class of duplicated upper stems. Never modifies the source."""
from pathlib import Path
import numpy as np
from scipy.ndimage import gaussian_filter
import trimesh as tm
from local_fit import as_solid
from branches import repairable_sprout,upright_stems
from ground import master_track
from assembly_geometry import require,check_part,volume
from feature_contract import count
from slice_check import read,digest,save
from fidelity import raster
from visible_surface import EMPTY

def field_tool(x,y,lower,upper):
    # Closed triangulated height field. The boundary stays above the surface.
    n=len(lower)
    j,i=np.indices((n,n)); ids=i+j*n
    p=ids[:-1,:-1].ravel()
    top=np.vstack([np.c_[p,p+1,p+n+1],np.c_[p,p+n+1,p+n]])
    edge=np.r_[ids[0,:-1],ids[:-1,-1],ids[-1,::-1][:-1],ids[::-1,0][:-1]]
    e=np.roll(edge,-1); N=n*n
    faces=np.vstack([top[:,::-1],top+N,np.c_[edge,e,e+N],np.c_[edge,e+N,edge+N]])
    bot=np.c_[x.ravel(),y.ravel(),lower.ravel()]
    tool=tm.Trimesh(np.vstack([bot,np.c_[bot[:,:2],np.full(N,upper)]]),faces,process=False)
    require(tool.is_volume,'invalid donor surface')
    return as_solid(tool)

def remove_duplicate(mesh):
    from revision_core import to_mesh
    _,feet=master_track(mesh)
    data=repairable_sprout(mesh,feet)
    keep,extra=data['stems']
    H=mesh.extents[2]; center=data['paired_midline_mm']
    u,v=extra['xy_mm']; flip=np.sign(u-center)
    extent=np.array(extra['extent'])
    d=float(np.ptp(extent,axis=0).max())
    n=145
    span=2.45*d
    ticks=(np.arange(n)-(n-1)/2)*span/n
    x,y=np.meshgrid(ticks+u,ticks+v)
    tri=mesh.triangles.astype('f')
    donor=raster(tri,[2*center-u,v,0],span,n,0,90)[::-1,::-1].copy()
    original=raster(tri,[u,v,0],span,n,0,90)[::-1].copy()
    margin=(x-center)*flip
    main=keep['upper_extent'][int(flip>0)][0]
    protected=(main-center)*flip
    inside_edge=(extra['upper_extent'][int(flip<0)][0]-center)*flip
    gap=inside_edge-protected
    require(gap>.03*d,'insufficient separation for a local repair')
    boundary=protected+.05*gap
    s=np.maximum(abs(x-u),abs(y-v))/d
    outer=(s<1.14)&(margin>=boundary)&(donor>EMPTY)&(original>EMPTY)
    valid=(s<.52)&outer
    skirt=outer&(s>.84)
    require(valid.mean()>.07 and skirt.mean()>.04,'opposite surface missing')
    require(float(np.median(abs(donor[skirt]-original[skirt])))<.16*d,'not bilaterally similar at the root')
    require(float(np.percentile(original[valid]-donor[valid],90))>.4*d,'no distinct excess over opposite side')
    cap=extra['top']+d*.62
    stock=as_solid(mesh)
    check_part(stock,'original')
    require(keep['levels']>=6,'missing primary')
    # Extend the measured opposite surface into the boundary using a rising skirt.
    # Extra stock beyond the narrow window cannot be removed.
    fade=np.maximum(np.clip((s-.68)/.41,0,1),np.clip((boundary+.42*gap-margin)/(.42*gap),0,1))
    fade=np.maximum(fade,np.clip((np.maximum(abs(x-u),abs(y-v))/.5/span-.83)/.12,0,1))
    floor=max(extra['base']-.82*d,mesh.bounds[0,2]+H*.29)
    z=np.maximum(floor,gaussian_filter(np.where(donor>EMPTY,donor,0),.85))
    z=np.where(outer,np.minimum(z+fade**2*3*d,cap-.22*d),cap-.22*d)
    removed_before=stock.volume()
    fails=[]
    for allowance in (.015,.035,.065):
        lower=np.minimum(z+d*allowance,cap-.12*d)
        tool=field_tool(x,y,lower,cap)
        try:
            fixed=stock-tool
            parts=sorted(fixed.decompose(),key=lambda t:t.volume(),reverse=True)
            chips=[dict(mm3=float(t.volume()),bbox_mm=list(t.bounding_box())) for t in parts[1:]]
            for t in chips:
                low,high=np.asarray(t['bbox_mm']).reshape(2,3)
                require(low[2]>=floor-.01 and high[2]<=cap and
                        np.all(np.abs(np.asarray([low[:2],high[:2]])-[u,v])<=span/2),
                        'material detached outside verified region')
            require(sum(abs(t['mm3']) for t in chips)<.001*removed_before,'detached unrelated detail')
            fixed=parts[0]
            check_part(fixed,'surface after removal')
            loss=removed_before-volume(fixed)
            require(1e-6<loss<.008*removed_before,'excess material loss')
            # Use independent cutter intersection for mass balance. Subtracting the whole
            # original from an identical surface creates coincident slivers on dense scans.
            balance=abs(loss-volume(stock ^ tool)-sum(t['mm3'] for t in chips))
            require(balance<1e-5,'local mass balance failed')
            result=to_mesh(fixed).copy()
            require(result.is_volume and result.body_count==1,'invalid mesh export')
            proof=upright_stems(result,master_track(result)[1])
            # Verify a real exterior surface, including thin spikes below the count threshold.
            remaining=raster(result.triangles.astype('f'),[u,v,0],span,n,0,90)[::-1]
            sample=outer&(margin>inside_edge-.22*gap)&(s<.65)&(original>=extra['base'])
            residual=(remaining-np.maximum(donor,extra["base"]))[sample]
            require(len(residual) and float(residual.max())<.32*d,'raised fragment left in the repair')
            require(proof['status']=='one_supported' and
                np.linalg.norm(np.subtract(keep['xy_mm'],proof['stems'][0]['xy_mm']))<d*.06,'remaining stem changed')
            # Outside the donor footprint all original samples must be present, including the muzzle.
            from scipy.spatial import cKDTree
            vs=np.asarray(mesh.vertices)
            inside=(abs(vs[:,0]-u)<=span*.5)&(abs(vs[:,1]-v)<=span*.5)&(vs[:,2]>=floor-.01)
            diff=cKDTree(result.vertices).query(vs[~inside])[0].max()
            require(diff<.001,'unrelated surface changed')
            return result,dict(balance_error_mm3=balance,before=data,after=proof,mode='opposite_surface_upper_envelope',
                   detached_in_window=chips,removed_mm3=loss,removed_pct=100*loss/removed_before,outside_max_mm=float(diff),
                   guard_mm=[float(u),float(v),span,floor],allowance_mm=allowance*d,
                   outside_vertex_count=int((~inside).sum()),earlier_rejections=fails)
        except ValueError as exc:fails.append(str(exc))
    raise ValueError('local recovery blocked: '+str(fails))

def recover(root):
    from intake import capture,check
    from master_for_print import load_any_mesh,orient_and_scale
    info=check(root)
    require(info['phase']=='mesh','reject an inspected mesh first')
    d=read(root/'observed.json')
    require(d['form']=='quadruped' and count(d,'tail')==1 and d['tail_profile']=='round'
            and not any(count(d,r) for r in ('wing','ribbon','accessory')),'unsupported tail configuration')
    files=info['events'][-1]['files']
    attempt=next(iter(files)).split('/')[0]
    require(attempt.startswith('mesh-'),'no rejected mesh')
    if (root/attempt/'repair.json').is_file():
        # Every attempt starts from the unaltered first reconstruction.
        attempt=read(root/attempt/'repair.json')['preserved']
        require(attempt.startswith('mesh-') and Path(attempt).name==attempt,'unbound repair source')
    src=root/attempt/'raw.glb'
    require(src.exists(),'requires raw GLB')
    ev=read(root/attempt/'fidelity.json')
    require(ev['sha256']==digest(src),'mesh changed')
    if (src.parent/'result.json').is_file():
        decision=read(src.parent/'result.json')
        require(not decision['accepted'] and 'tail_roots' in decision['issues'],'no duplicate reported')
    else:
        require('multiple protrusions for one tail' in ev['blocking'],'no confirmed discrepancy')
    m=orient_and_scale(load_any_mesh(src),src,180.)
    fixed,log=remove_duplicate(m)
    fixed.apply_transform(tm.transformations.rotation_matrix(-np.pi/2,[1,0,0]))
    fixed.apply_scale(.001)
    import tempfile
    with tempfile.TemporaryDirectory(dir=root) as folder:
        out=Path(folder)/'candidate.glb'
        fixed.export(out)
        log.update(input_sha256=digest(src),output_sha256=digest(out),preserved=attempt)
        capture(root,'mesh',out,repair=log)
