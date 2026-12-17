"""Local support masks and sliced-path checks for an editable, rigid A1 project.

The joint frame is always recovered from the cut and the actual STL transform.
A missing mating part is normal on a repair plate. The bore, if present, is
checked irrespective of whether its mate is printed in the same job.
"""
from __future__ import annotations

from dataclasses import dataclass

from pathlib import Path
import re
import tempfile
import zipfile
from xml.etree import ElementTree as ET

import numpy as np

import a1_project as ap
from assembly_geometry import frame, require
from revision_core import digest
from slice_check import scalar


@dataclass
class Socket:
    name: str
    child: str
    index: int
    side: str
    joint: dict
    fit: dict
    mouth: np.ndarray  # STL coordinates
    axes: np.ndarray   # +Z into the cavity
    bore: float
    radius: float      # includes flex clearance and slots
    depth: float
    sleeve: float
    nozzle: float

    @property
    def kind(self):
        return self.joint['type']

    @property
    def upright(self):
        return bool(np.linalg.norm(self.axes[:,2]-[0,0,1]) < 1.e-5)

    @property
    def axial_probe(self):
        j=self.joint
        return (self.kind=='dowel' and not self.upright and
                0.2<=abs(self.axes[2,2]) and self.radius>=3*self.nozzle and
                2*self.nozzle<j.get('pin_length_mm',0)/2<self.depth and
                0<j.get('diameter_mm',0)<2*self.bore)

    def describe(self):
        return dict(part=self.name, child=self.child, joint_index=self.index,
                    side=self.side, kind=self.kind, axis=self.axes[:,2].tolist(),
                    upright=self.upright, mouth_stl_mm=self.mouth.tolist(),
                    radius_mm=self.radius, depth_mm=self.depth, bore_radius_mm=self.bore)

    def blockers(self, mesh):
        # Keep downward-facing petal soles at the opening eligible for support.
        # The remaining faces are selected by all three vertices, in joint space.
        v=np.einsum('ij,jk->ik',mesh.vertices-self.mouth,self.axes)
        eps=self.nozzle/50
        inside=(np.hypot(*v[:,:2].T)<=self.radius+self.nozzle/12)
        inside &= (v[:,2]>=-eps) & (v[:,2]<=self.depth+eps)
        return inside[mesh.faces].all(1) & (v[:,2]>eps)[mesh.faces].any(1)


def _lip_geometry(mesh, mouth, axes, bore, nozzle):
    # The four-petal generator emits cylindrical rings on both sides of
    # the flex moat. Measure them on this mesh rather than copying a gap.
    v=np.einsum('ij,jk->ik',mesh.vertices-mouth,axes)
    lip=v[abs(v[:,2])<nozzle/50,:2]
    radii,counts=np.unique(np.round(np.linalg.norm(lip,axis=1),3),return_counts=True)
    rings=radii[(counts>=12) & (radii>bore+nozzle/2)]
    require(len(rings)>=2,'ambiguous socket lip: missing sleeve or moat ring')
    return float(rings[0]),float(rings[1])


def _plan(data, meshes, report, nozzle):
    sockets=[]; pins=set(); flags=[]
    checks=(report or {}).get('checks',[])
    for cut in data.get('cuts',[]):
        child,parent=cut['child'],cut['parent']
        for index,j in enumerate(cut['joints']):
            kind=j['type']
            if kind in ('dowel','magnet'):
                sides=('child','parent')
                if 'pin' in j:
                    pins.update(n for n in meshes if n.split('__',1)[0]==j['pin'])
            elif kind in ('peg','d_peg'):
                sides=('parent',) if j.get('peg_on')=='child' else ('child',)
            elif kind in ('ball','swivel'):
                sides=('child',)
            else:
                if {child,parent} & meshes.keys():flags.append(f'{child}: unsupported {kind} interior')
                continue
            for side in sides:
                name=cut[side]
                if name not in meshes:continue
                found=[c for c in checks if c['kind']==kind and c['child']==child and
                       c.get('parent',parent)==parent and c.get('joint_index',index)==index]
                fit=next((c for c in found if c.get('status')=='applied'),{})
                t=np.array(data['parts'][name]['model_to_stl'],float)
                axes=t[:3,:3]@frame(cut)
                require(np.allclose(axes.T@axes,np.eye(3),atol=1.e-6),'non-rigid joint frame')
                if side=='parent':
                    axes[:,1:]*=-1
                offset=float(j.get('center_offset_mm',0))
                mouth=(t@[*j['center_mm'],1])[:3]-axes[:,2]*offset
                radius=bore=float(j['socket_diameter_mm'])/2
                depth=float(j['socket_depth_mm'])
                sleeve=bore
                if kind=='ball':
                    sleeve,radius=_lip_geometry(meshes[name],mouth,axes,bore,nozzle)
                if kind=='d_peg' and fit:
                    radius=max(radius,float(np.hypot(fit['slot_back_mm'],fit['slot_half_mm'])))
                    depth=max(depth,float(fit['tab_length_mm']))
                if 'roof_z_mm' in fit:
                    depth=max(depth,float(fit['roof_z_mm'])+offset)
                sockets.append(Socket(name,child,index,side,j,fit,mouth,axes,bore,
                                      radius,depth,sleeve,nozzle))
    return sockets,pins,flags


def _project(path,data,meshes,report):
    rows,cfg,_=ap.load_plate(path)
    require(rows.keys()==meshes.keys(),'declared and actual object inventories differ')
    for n,r in rows.items():
        m=r['mesh']; given=meshes[n]
        require(np.array_equal(m.faces,given.faces) and m.vertices.shape==given.vertices.shape and
                np.max(abs(m.vertices-given.vertices))<1.e-6,f'{n}: foreign or reordered mesh')
    nozzle=float(scalar(cfg['nozzle_diameter']))
    require(nozzle>0,'invalid nozzle diameter')
    return rows,cfg,_plan(data,meshes,report,nozzle)


def _files(z):
    model=ET.fromstring(z.read(ap.MAIN))
    return {o.get('id'):o.find('./{*}components/{*}component').get(
        '{'+ap.PROD+'}path').lstrip('/') for o in model.findall('./{*}resources/{*}object')}


def _set_option(obj,k,v):
    node=obj.find(f"metadata[@key='{k}']")
    if node is None:obj.insert(1,ET.Element('metadata',key=k,value=v))
    else:node.set('value',v)


def _block(raw,mask):
    # Only the native, unsliced format from a1_project is writable. Do not
    # silently overwrite any incompatible user-painted selection.
    items=re.split(rb'(<triangle [^>]+/>)',raw)
    require(len(items)==2*len(mask)+1,'unsupported triangle layout')
    for i in np.flatnonzero(mask):
        token=items[2*i+1]
        if b'paint_supports=' in token:
            require(b'paint_supports="8"' in token,'conflicting support paint')
        else:items[2*i+1]=token[:-2]+b' paint_supports="8"/>'
    return b''.join(items)


def _status(targets,flags):
    if flags:return 'review'
    return 'passed' if targets else 'not_applicable'


def paint(project_path,data,meshes,fit_report):
    """Atomically paint only bore faces. Keep the global support preset."""
    path=Path(project_path)
    rows,_,(sockets,pins,flags)=_project(path,data,meshes,fit_report)
    masks={}; targets=[]; objects={}
    for s in sockets:
        m=s.blockers(meshes[s.name])
        require(m.any(),f'{s.name}: no bore triangles found for {s.kind}')
        masks.setdefault(s.name,np.zeros_like(m))[:] |= m
        targets.append(dict(**s.describe(),blocked_faces=int(m.sum())))
        if not s.upright and not s.axial_probe:flags.append(f'{s.name}: non-vertical {s.kind} socket')
    with tempfile.TemporaryDirectory(dir=path.parent,prefix='.support-') as d:
        temp=Path(d)/path.name
        with zipfile.ZipFile(path) as a,zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED,compresslevel=4) as b:
            require(not any(f.endswith('.gcode') for f in a.namelist()),'refusing to modify a sliced archive')
            files=_files(a)
            assignments={files[rows[n]['id']]:m for n,m in masks.items()}
            meta=ET.fromstring(a.read(ap.SET))
            for obj in meta.findall('object'):
                n=ap.components(obj)['name']
                bare=n in pins or (n=='base' and n not in data.get('parts',{}))
                if bare:_set_option(obj,'enable_support','0')
                if bare and n=='base':
                    _set_option(obj,'brim_type','no_brim')
                    _set_option(obj,'brim_width','0')
                objects[n]=dict(no_support=bare,blocked_faces=int(masks[n].sum()) if n in masks else 0)
            ET.indent(meta)
            for f in a.namelist():
                raw=a.read(f)
                if f==ap.SET:raw=ET.tostring(meta,encoding='UTF-8',xml_declaration=True)
                elif f in assignments:raw=_block(raw,assignments[f])
                b.writestr(f,raw)
        temp.replace(path)
    return dict(project_sha256=digest(path),objects=objects,targets=targets,flags=flags,
                status=_status(targets,flags))


def audit(project_path,workdir,data,meshes,fit_report):
    from path45_scan import scan
    return scan(Path(project_path),Path(workdir),data,meshes,fit_report)
