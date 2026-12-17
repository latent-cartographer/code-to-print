"""Integral cantilever for a printable flat on an existing D socket."""
from __future__ import annotations

import io
import math

import manifold3d as md
import numpy as np
from scipy.interpolate import PchipInterpolator
import trimesh as tm

from assembly_geometry import EPS, Solid, positive, require, volume
from revision_core import to_mesh, to_solid, validate_mesh


def check_stl(mesh):
    """Reject coincident vertices/triangles that collapse when exported as float32."""
    exported=tm.load_mesh(io.BytesIO(mesh.export(file_type='stl')), file_type='stl')
    validate_mesh(exported,'STL round trip')
    require(len(exported.faces)==len(mesh.faces) and len(exported.vertices)==len(mesh.vertices),
            'STL round trip lost geometry')
    return mesh


def _profile(q, width, layer):
    """Loft the socket along Z. A smooth nose opposed by two quiet bearing pads."""
    f=q['flat_mm']
    t=q['tab_half_mm']-.125*width
    z=q['cam_z_mm']
    end=q['depth_mm']
    arc=q['socket_radius_mm']
    x=q['cam_x_mm']
    start=q['tab_tip_mm']
    lead=.45*width
    front=PchipInterpolator([0.,lead,.42*z,.80*z,z,1.4*z,1.94*z,2.25*z,end],
        [start,start,f-.18*(f-x),x+.12*(f-x),x,x+.26*(f-x),f-.15*(f-x),f,f])
    knots=np.unique(np.round(np.r_[np.arange(0,end,layer),front.x,1.7*width],7))
    rings=[]
    for h in np.r_[-.3*width,knots]:
        base=f+np.interp(h,[lead,1.7*width],[start-f,0.])
        radius=base+(arc-f)
        a0=math.acos(base/radius)
        angles=np.linspace(a0,2*np.pi-a0,137)
        # Two broad arcuate contacts oppose spring movement without a latch.
        delta=np.abs(np.abs(np.degrees(angles)-180.)-33.)
        envelope=np.interp(h,[.30*z,.90*z,.74*end,.9*end],[0,1,1,0])
        pad=q['pad_mm']*envelope*(.5+.5*np.cos(np.pi*np.clip(delta/17,0,1)))
        edge=np.c_[np.cos(angles)*(radius-pad),np.sin(angles)*(radius-pad)]
        yy=np.linspace(-t,t,19)
        xx=base+(float(front(np.clip(h,0.,end)))-base)*(.5+.5*np.cos(np.pi*yy/t))
        pts=np.vstack((edge,np.c_[xx,yy]))
        rings.append(np.c_[pts,np.full(len(pts),h)])
    n=len(rings[0])
    v=np.vstack(rings)
    i=np.arange(n)
    j=(i+1)%n
    k=len(v)
    tris=[np.c_[i*0+k,j,i],np.c_[i*0+k+1,i+k-n,j+k-n]]
    for p in range(0,k-n,n):
        tris.extend((np.c_[i,j,j+n]+p,np.c_[i,j+n,i+n]+p))
    v=np.vstack((v,[0,0,v[0,2]],[0,0,v[-1,2]]))
    return to_solid(validate_mesh(tm.Trimesh(v,np.vstack(tris),process=False),'D bore'))


def _slots(q, w):
    # Side slots, back gap and an undercut beyond the socket floor isolate
    # the tab at the mouth. Its root remains connected at the far end.
    tip=q['slot_front_mm']
    half=q['tab_half_mm']
    side=q['slot_half_mm']
    back=q['tab_back_mm']
    length=q['tab_length_mm']
    end=q['depth_mm']
    box=lambda x,y,a,b:md.CrossSection.square([a,b]).translate([x,y])
    u=box(tip,-side,q['slot_back_mm']-tip,2*side)-box(tip-w,-half,back-tip+w,2*half)
    sl=u.extrude(length+w).translate([0,0,-w])
    behind=q['flat_mm']-.05*w
    gap=box(tip+.10*w,-half-w,behind-tip-.10*w,2*(half+w))
    return sl+gap.extrude(length-end+.35*w).translate([0,0,end-.5*w])


def _skin(tri, q, wall):
    """Conservative outside-skin test. Refine ambiguous face boxes only."""
    depth=q['depth_mm']
    radii=np.linalg.norm(tri[:,:,:2],axis=2)
    inner=(radii.max(axis=1)<q['old_radius_mm']+.0001)&(tri[:,:,2].max(axis=1)<depth+.0001)
    keep=~inner&(tri[:,:,2].max(axis=1)>.00002)
    work=tri[keep]
    lo=np.array([q['slot_front_mm'],-q['slot_half_mm'],0.])
    hi=np.array([q['slot_back_mm'],q['slot_half_mm'],q['tab_length_mm']])
    radius=q['socket_radius_mm']+q['tab_tip_mm']-q['flat_mm']
    require(len(work)>0,'missing exterior wall')
    for _ in range(12):
        v,w=work.min(axis=1),work.max(axis=1)
        side=np.linalg.norm(np.maximum(np.maximum(v-hi,lo-w),0.),axis=1)
        radial=np.linalg.norm(np.maximum(np.maximum(v[:,:2],-w[:,:2]),0.),axis=1)
        cylinder=np.hypot(np.maximum(0,radial-radius),np.maximum(0,v[:,2]-depth))
        near=work[np.minimum(side,cylinder)<wall]
        if not len(near):
            return
        pts=near.reshape(-1,3)
        distance=np.linalg.norm(np.maximum(np.maximum(pts-hi,lo-pts),0.),axis=1)
        bore=np.hypot(np.maximum(0,np.linalg.norm(pts[:,:2],axis=1)-radius),
                      np.maximum(0,pts[:,2]-depth))
        require(min(distance.min(),bore.min())>=wall and len(near)<20000,
                'D key relief would exceed the wall allowance')
        a,b,c=near.transpose(1,0,2)
        p,r,s=(a+b)*.5,(b+c)*.5,(c+a)*.5
        work=np.stack([[a,p,s],[b,r,p],[c,s,r],[p,r,s]],axis=2).transpose(2,1,0,3).reshape(-1,3,3)
    raise ValueError('insufficient proof of D key skin clearance')


def _path(socket, peg, q, width):
    # Trim the moving operand just beyond the working envelope. The assembly
    # pass checks all other external contacts. Keep the actual printed contour.
    radius=q['slot_back_mm']+q['slot_half_mm']
    depth=q['depth_mm']
    guard=Solid.cylinder(depth+width,radius,circular_segments=96).translate([0,0,.000025])
    pin=peg^guard
    expected=(Solid.cylinder(q['peg_depth_mm'],q['peg_radius_mm'],circular_segments=96)
              .trim_by_plane((-1,0,0),-q['peg_flat_mm']))^guard
    require(volume(pin-expected)+volume(expected-pin)<1.e-3,
            'D key geometry disagrees with measured axis or assembly dimensions')
    home=socket^guard
    lo,hi=np.array(q['cam_bounds_mm'])
    allowed=Solid.cube(hi-lo).translate(lo)
    n=math.ceil(depth/(.5*width))
    paths=[]
    for drift in [0., -q['offset_mm']]:
        maximum=0.
        samples=[]
        for z in np.linspace(0.,depth,n+1):
            hit=home^pin.translate([drift,0.,-z])
            maximum=max(maximum,volume(hit-allowed))
            samples.append(volume(hit))
        require(maximum<EPS and samples[-1]<EPS and samples[0]>EPS,
                'D key blocks insertion, misses spring, or touches outside cam')
        paths.append(dict(offset_x_mm=drift,samples=len(samples),peak_rigid_mm3=maximum,
                          seated_cam_mm3=samples[0],max_cam_mm3=max(samples)))
    return paths


def spring_socket(source, mate, at, peg_at, j, width, layer):
    """Free tip on bed, resilient root at depth. Keep the mating D pin untouched."""
    require(np.allclose(at[:3,2],[0.,0.,1.],atol=1.e-6) and abs(at[2,3])<1.e-5,
            'D socket needs a vertical axis and bed-contact mouth')
    r=positive(j['diameter_mm'],'peg diameter')/2
    old=positive(j['socket_diameter_mm'],'socket diameter')/2
    depth=positive(j['socket_depth_mm'],'socket depth')
    shank=positive(j['depth_mm'],'peg depth')
    require(r>=5*width and depth>=9*width and depth>shank and
            abs(old-r-j['radial_clearance_mm'])<1.e-6, 'undersized or inconsistent D joint')
    # The D plane convention is shared with Joint.shape. Widths are process
    # allowances, and the symmetric relief is capped by the available D chord.
    clearance=min(.35*width,.75*(old-r))
    stop=min(.165*width,.50*clearance)
    lead=.4*width
    flat=.60*r+clearance
    half=min(3.*width,.48*r)
    back=flat+2.75*width
    side=half+1.65*width
    land=.60*r
    peak=min(.26*shank,3.*width)
    require(peak>=2.*width and stop>=.12*width and
            side<math.sqrt((r+clearance)**2-flat**2),
            'D key has insufficient room for a resilient tongue')
    # Screen geometrically for excessive nominal deflection. Not a material
    # stress calculation. The actual spring force must be measured on a print.
    shift=1.04*stop
    q=dict(peg_radius_mm=r,peg_depth_mm=shank,peg_flat_mm=land,depth_mm=depth,old_radius_mm=old,
           socket_radius_mm=r+clearance,flat_mm=flat,pad_mm=clearance-stop,
           tab_tip_mm=flat+lead,slot_front_mm=flat-1.55*width,
           cam_z_mm=peak,offset_mm=shift,wall_mm=max(3*width,j.get('min_wall_mm',0.)))
    plane=at.copy()
    plane[:2,2]=0.
    plane[2]=[0.,0.,1.,0.]
    stock=source.copy()
    stock.vertices[np.abs(stock.vertices[:,2])<1.e-5,2]=0.
    validate_mesh(stock,'bed face')
    local=stock.copy().apply_transform(np.linalg.inv(plane))
    # Rounded corners of a narrow limb can leave insufficient skin on only
    # one side. Shrink the free space before considering a thinner spring;
    # never sacrifice the wall, the pin, or its two locating pads.
    for compression in (0., .5, .75, 1.):
        w=half-.55*width*compression
        b=back-.28*width*compression
        length=depth+(1.55-.95*compression)*width
        arm=length-peak
        approach=min(.36*width,.058*r,.014*arm**2/(1.5*(b-flat)))
        require(approach-shift>.08*width, 'D key too short to preserve preload')
        q.update(slot_compaction=compression,tab_length_mm=length,tab_half_mm=w,tab_back_mm=b,
                 slot_back_mm=b+(1.8-.28*compression)*width,
                 slot_half_mm=w+(1.65-.225*compression)*width,
                 cam_x_mm=land-approach,preload_mm=approach,residual_shifted_mm=approach-shift,
                 cam_bounds_mm=[[land-approach-.01*width,-w,.45*width],[land+.01*width,w,2.25*peak]],
                 nominal_beam_strain_estimate=1.5*(b-flat)*approach/arm**2)
        try:
            _skin(local.triangles,q,q['wall_mm'])
            break
        except ValueError:
            if compression==1.:
                raise
    tool=Solid.cylinder(depth+.5*width,old+.8*width,circular_segments=96)
    slot=_slots(q,width).transform(plane[:3])
    bore=_profile(q,width,layer).transform(plane[:3])
    solid=to_solid(stock)
    old_bore=Solid.cylinder(depth,old,circular_segments=96).trim_by_plane((-1,0,0),-(land+old-r))
    undo=old_bore.transform(plane[:3])
    require(volume(undo^solid)<.001,'old socket volume does not match graph')
    # When the plug's bottom triangulation happens to align with that of
    # the stock, the union can leave sub-ULP slivers. Shift only its angular
    # phase, never the socket or tab. Verify the actual STL each time.
    for phase in (0., 1.25, 2.5):
        try:
            plug=tool.rotate([0,0,phase]).transform(plane[:3])
            filled=solid+plug
            require(abs(volume(filled)-volume(solid)-volume(undo))<.001,
                    'plug changed material outside the hole')
            changed=check_stl(validate_mesh(to_mesh((filled-bore)-slot),'spring socket'))
            break
        except ValueError:
            if phase==2.5:
                raise
    require(np.allclose(changed.bounds,source.bounds,atol=.00002,rtol=0.),'spring changed outside bounds')
    mate_local=to_solid(mate).transform(np.linalg.inv(peg_at)[:3])
    q['insertion']=_path(to_solid(changed).transform(np.linalg.inv(plane)[:3]),mate_local,q,width)
    return changed,q
