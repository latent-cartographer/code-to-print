"""Process-aware internal fit changes. Operates on print-frame meshes, never recipes.

The assembly graph supplies every centre, axis and scale. Keep a successful
interface local, fail a family of loose pins together, and record unsupported
or unproved changes without replacing their source geometry.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.interpolate import PchipInterpolator
import trimesh as tm

from assembly_geometry import EPS, Solid, frame, positive, require, volume
from revision_core import to_solid, to_mesh, validate_mesh
from fit45_tab import spring_socket, check_stl


def _placement(data, name, cut, j, reverse=False):
    pose = np.eye(4)
    pose[:3, :3] = frame(cut)
    if reverse:
        pose[:3, 1:3] *= -1
    pose[:3, 3] = j['center_mm']
    transform = np.asarray(data['parts'][name]['model_to_stl'], float)
    require(transform.shape == (4, 4) and np.isfinite(transform).all() and
            np.allclose(transform[3], [0, 0, 0, 1]) and
            np.allclose(transform[:3, :3].T @ transform[:3, :3], np.eye(3), atol=1.e-7) and
            np.isclose(np.linalg.det(transform[:3, :3]), 1), 'expected a rigid print placement')
    return transform @ pose


def _cylinder(r, z0, z1, top=None):
    return Solid.cylinder(z1-z0, r, r if top is None else top, 96).translate((0, 0, z0))


def _roof(source, tf, j, width, layer):
    """Cut only the ceiling. Form a ramp from inside the current void.

    On ball sockets the intersection lies above the friction lands. The guide
    cone starts *inside* the bore. A swivel retains an annular end stop.
    """
    require(np.allclose(tf[:3, 2], [0., 0., 1.], atol=1.e-6), 'socket axis must face the bed')
    radius = positive(j['socket_diameter_mm'], 'bore')/2
    wall = max(3*width, positive(j['min_wall_mm'], 'wall'))
    tip = 1.05*width
    require(radius > 3*width, 'bore too narrow for independent ceiling')
    slope = max(1.10, layer/(.35*width))
    if j['type'] == 'ball':
        # Near the 45 degree overhang, leave all lower retaining surfaces alone.
        deck = radius
        tangent = slope / math.hypot(1., slope)
        anchor = min(.68, tangent-.045)*radius
        apex = math.sqrt(radius**2-anchor**2) + slope*anchor
        base = tangent*radius
        bottom = apex-base*slope
        require(bottom > max(.35*radius, 2*width) and anchor > tip, 'cone too close to contact lands')
        # The sphere's polygonal wall is inscribed. The cutter must start inside it.
        require(math.hypot(bottom, base) < radius*.999, 'cone touches retaining geometry')
        start = .86*radius
    else:
        deck = positive(j['socket_depth_mm'], 'socket depth')
        anchor = radius-.75*width
        apex = deck + slope*anchor
        bottom = deck-.25*width
        base = (apex-bottom)/slope
        start = deck+.001
    roof = apex-tip*slope
    require(roof > deck+layer, 'no useful roof relief')
    # Everything beyond the original floor, including the roof cap, must
    # remain solid through the requested wall. Probe a circumscribed cone.
    secant = 1/math.cos(math.pi/96)
    shell = wall*math.hypot(1., 1./slope)
    stock = _cylinder(((apex-start)/slope+shell)*secant, start, roof,
                      (tip+shell)*secant) + _cylinder((tip+shell)*secant, roof, roof+wall)
    if j['type'] == 'ball':
        # Nominal sphere and tiny triangle-inscription tolerance are already void.
        stock -= Solid.sphere(radius*1.004, 96)
    old = to_solid(source)
    if j['type']=='ball':
        # Demand an actual spherical cavity and a correctly registered centre.
        pilot=Solid.sphere(.99*positive(j['diameter_mm'],'ball diameter')/2,96)
        require(abs(deck+j['center_offset_mm']-j['socket_depth_mm'])<.001,
                'ball height disagrees with the assembly')
    else:
        pilot=_cylinder(.995*positive(j['mouth_diameter_mm'],'mouth')/2, .01, deck-.01)
    require(volume(old^pilot.transform(tf[:3]))<EPS,'socket does not align with assembly')
    missing = volume(stock.transform(tf[:3])-old)
    require(missing <= EPS, f'insufficient ceiling wall, missing {missing:.6g} mm³')
    tool = _cylinder(base, bottom, roof, tip).rotate([0, 0, 360/(96*3)]).transform(tf[:3])
    expect = volume(old ^ tool)
    require(expect > EPS, 'ceiling already relieved or invalid socket coordinates')
    changed = validate_mesh(to_mesh(old-tool), 'socket roof')
    require(np.allclose(changed.bounds, source.bounds, atol=1.e-6, rtol=0.) and
            abs(source.volume-changed.volume-expect) < EPS, 'ceiling edit changed outer envelope')
    # In addition to the wall check, preserve the original bore's lower surfaces.
    removed = (old ^ tool).transform(np.linalg.inv(tf)[:3])
    zmin = removed.bounding_box()[2]
    require(zmin > (max(.55*radius, 2*width) if j['type']=='ball' else deck-.001),
            'ceiling would alter bearing land or ramp')
    return check_stl(changed), dict(roof_z_mm=roof, flat_tip_mm=2*tip, stock_wall_mm=wall,
                         roof_start_mm=zmin, slope_deg=math.degrees(math.atan(slope)),
                         removed_mm3=expect, original_roof_z_mm=deck)


def _tube(shell, interior):
    """Wind outside from the bottom up, then the bore from the top down."""
    n=96
    a=np.arange(n)*2*np.pi/n
    i=np.arange(n)
    j=(i+1)%n
    ring=shell+interior
    points=[np.c_[x*np.cos(a), y*np.sin(a), np.full(n,z)] for x,y,z in ring]
    faces=[]
    for k in range(len(ring) if interior else len(ring)-1):
        s=k*n
        t=((k+1)%len(ring))*n
        faces.extend((np.c_[i+s,j+s,j+t],np.c_[i+s,j+t,i+t]))
    if not interior:
        p=n*len(points)
        points.append(np.array([[0.,0.,shell[0][-1]],[0.,0.,shell[-1][-1]]]))
        faces.extend((np.c_[j,i,i*0+p],np.c_[i+p-n,j+p-n,i*0+p+1]))
    return validate_mesh(tm.Trimesh(np.vstack(points),np.vstack(faces),process=False),'loose pin')


def _pins(primary, data, cut, j, width, layer):
    key = j['pin']
    placement = _placement(data, key, cut, j)
    require(abs(abs(placement[2, 2])-1)<1.e-8, 'loose pins require upright orientation')
    r = positive(j['socket_diameter_mm'], 'socket')/2
    radial = positive(j['radial_clearance_mm'], 'clearance')
    length = positive(j['pin_length_mm'], 'pin length')
    half = length/2
    require(r >= 5*width and half >= 8*width and radial >= .25*width,
            'insufficient room for three printable pin grades')
    pin = primary[key]
    require(abs(pin.extents[2]-length)<.001 and abs(pin.extents[0]-j['diameter_mm'])<.01 and
            abs(placement[2,3]-half)<.001 and j['socket_depth_mm'] > half and
            abs(r-radial-j['diameter_mm']/2)<.0001, 'pin does not match assembly')
    # Both clearances are radial. Limit the oval enlargement so a deflected
    # round profile still fits with the original holes unchanged.
    clearance = min(radial/2, .25*width)
    round_a = r-clearance
    round_b = r-clearance/2
    oval_x = r + min(.1*width, .02*r)
    oval_y = r - 2*clearance
    wall = max(2.35*width, .30*oval_x)
    lead = min(.80*width, .14*round_a)
    bore = min(2.1*width, round_b-3*width)
    require(bore > width and oval_y-wall > bore+.5*width, 'pin bores would merge grading')
    toe = max(.4*width,layer)
    shoulder = min(.2*half,toe+1.45*lead)
    def cylinder(radius, hollow):
        rings=[(radius-lead, radius-lead, 0.),
               (radius-lead, radius-lead, toe), (radius, radius, shoulder)]
        return _tube(rings+[(x,y,length-z) for x,y,z in rings[::-1]],
                     [(bore,bore,length),(bore,bore,0.)] if hollow else [])
    # A smooth cam on each end. The central waist remains a slip fit.
    z0=np.array([0.,toe,.13*half,.27*half,.60*half,.80*half,.91*half,half])
    guide=r-clearance*1.4
    x=PchipInterpolator(z0,[round_a-.7*lead,round_a-.7*lead,round_b,oval_x,oval_x,round_b,guide,guide])
    y=PchipInterpolator(z0,[oval_y-.55*lead,oval_y-.55*lead,oval_y,oval_y,oval_y,oval_y+.2*clearance,guide,guide])
    levels=np.unique(np.round(np.r_[z0,np.linspace(0.,half,1+math.ceil(half/layer))],8))
    rising=[(float(x(z)),float(y(z)),z) for z in levels]
    outer=rising+[(a,b,length-z) for a,b,z in rising[-2::-1]]
    inner=[(float(x(max(z0[2],min(z,length-z))))-wall,
            float(y(max(z0[2],min(z,length-z))))-wall,z) for _,_,z in reversed(outer)]
    require(min(min(a-c,b-d) for (a,b,_),(c,d,_) in zip(outer,reversed(inner))) >= 1.5*width,
            'oval pin wall too thin at lead-in')
    parts={'A':cylinder(round_a,False),'B':cylinder(round_b,True),'C':_tube(outer,inner)}
    for part in parts.values():
        part.apply_translation([0,0,-half])
        part.apply_transform(placement)
        part.apply_translation([0,0,-part.bounds[0,2]])
    # Actual bore stock on both sides, not just the graph clearance. Verify
    # intrusion is confined to the two oval bulges and leaves room to ovalize.
    checks=[]
    for side,name in enumerate((cut['parent'],cut['child'])):
        transform=_placement(data,name,cut,j,reverse=side==0)
        solid=to_solid(primary[name])
        probe=_cylinder(r*math.cos(math.pi/96)-.001, .001, half+.001).transform(transform[:3])
        require(volume(solid^probe)<EPS, 'mating bore smaller than declared')
        delta=transform@np.diag([1.,(-1 if side==0 else 1),(-1 if side==0 else 1),1.])@np.linalg.inv(placement)
        hits={k:volume(solid^to_solid(m).transform(delta[:3])) for k,m in parts.items()}
        require(hits['A']<EPS and hits['B']<EPS and hits['C']>EPS,
                'unverified cylindrical clearance or oval contact')
        checks.append(dict(part=name,contact_mm3=hits))
    for part in parts.values():
        check_stl(part)
    return parts,dict(pin=key,diameters_mm={'A':2*round_a,'B':2*round_b,'C':[2*oval_x,2*oval_y]},
                     bore_mm=2*r, pin_length_mm=length, nominal_compression_mm=oval_x-r,
                     half_clearance_minor_mm=r-oval_y, checks=checks)


def optimize(data, meshes, *, nozzle_mm=0.4, layer_mm=0.12):
    """Return print-oriented primary parts, optional alternate pins and evidence.

    No change to the input dictionary or meshes. Review means the original
    geometry remains for that joint, not that the attempted modification passed.
    """
    width = positive(nozzle_mm, 'nozzle diameter')
    layer = positive(layer_mm, 'layer height')
    require(.15*width <= layer <= .65*width, 'unsupported layer to nozzle ratio')
    primary = dict(meshes)
    extras = {}
    checks = []
    groups = {k:{} for k in 'ABC'}
    pending = []
    for cut in data.get('cuts', []):
        n, parent = cut['child'], cut['parent']
        for index,joint in enumerate(cut['joints']):
            kind=joint['type']
            row=dict(child=n, parent=parent, kind=kind, joint_index=index, physical_verified=False)
            checks.append(row)
            if kind not in ('ball', 'swivel', 'd_peg', 'dowel'):
                row.update(status='not_applicable',reason='no matching retention operation')
                continue
            try:
                if kind == 'dowel':
                    options,result=_pins(primary,data,cut,joint,width,layer)
                    pending.append((row, options))
                else:
                    reverse=kind=='d_peg' and joint.get('peg_on')=='child'
                    socket,shaft=(parent,n) if reverse else (n,parent)
                    at=_placement(data,socket,cut,joint,reverse)
                    row.update(socket=socket, local_to_stl=at.tolist())
                    if kind=='swivel' and joint['socket_diameter_mm']<=12*width:
                        row.update(status='not_applicable',short_bridge_mm=joint['socket_diameter_mm'],
                                   reason='retain short bridge and original pivot, inspect sliced span')
                        continue
                    if kind=='d_peg':
                        peg_at=_placement(data,shaft,cut,joint,reverse)
                        part,result=spring_socket(primary[socket],primary[shaft],at,peg_at,joint,width,layer)
                    else:
                        part,result=_roof(primary[socket],at,joint,width,layer)
                    primary[socket]=part
                row.update(result,status='applied',reason='')
            except ValueError as exc:
                row.update(status='review',reason=str(exc))
    if any(r['status']=='review' and r['kind']=='dowel' for r in checks):
        for row,_ in pending:
            row.update(status='review',reason='incomplete set of compatible loose pins')
    else:
        for row,subset in pending:
            key=row['pin']
            for group,part in subset.items():
                name=key if group=='A' else key+'__'+group
                require(name not in extras and (group=='A' or name not in primary)
                        and key not in groups[group], 'duplicate graded pin name')
                groups[group][key]=name
                (primary if group=='A' else extras)[name]=part
    return primary,extras,dict(checks=checks,pin_groups=groups if groups['A'] else {},
        changed=sorted(n for n in meshes if primary[n] is not meshes[n]),
        review=[r['child']+': '+r['reason'] for r in checks if r['status']=='review'],
        nozzle_mm=width, layer_mm=layer, physical_verified=False)
