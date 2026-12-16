"""A1 project export. All transforms are rigid translations of already oriented STLs."""
from __future__ import annotations

from dataclasses import dataclass
from html import escape
import itertools, math
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import uuid
import zipfile
from xml.etree import ElementTree as ET

import numpy as np
from scipy.spatial import cKDTree
import trimesh as tm

from assembly_geometry import require
from revision_core import digest,identity,read,save,validate_mesh
import slice_check as slicer


CORE='http://schemas.microsoft.com/3dmanufacturing/core/2015/02'
PROD='http://schemas.microsoft.com/3dmanufacturing/production/2015/06'
REL='http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel'
XML='<?xml version="1.0" encoding="UTF-8"?>\n'
MODEL=XML+f'<model unit="millimeter" xml:lang="en-US" xmlns="{CORE}" xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" xmlns:p="{PROD}" requiredextensions="p">\n'
VERSION='<metadata name="BambuStudio:3mfVersion">1</metadata>\n'
MAIN='3D/3dmodel.model'
SET='Metadata/model_settings.config'
CONFIG='Metadata/project_settings.config'
I='1 0 0 0 1 0 0 0 1'
T=I+' 0 0 0'
KINDS=['full','reprint','samples','base']


def components(blob):
    return {e.get('key'):e.get('value') for e in blob.findall('metadata') if e.get('key')}


def _rigid(node):
    xyz=np.fromstring(node.get('transform',T),sep=' ')
    require(xyz.shape==(12,) and np.isfinite(xyz).all() and np.allclose(xyz[:9],np.eye(3).flat,atol=1e-9,rtol=0),
            'expected one-to-one print orientation and no scaling')
    return xyz[9:]


def _read_geometry(raw):
    points=np.array(re.findall(rb'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"',raw),dtype=float)
    faces=np.array(re.findall(rb'<triangle v1="([0-9]+)" v2="([0-9]+)" v3="([0-9]+)"',raw),dtype=int)
    require(len(points)==raw.count(b'<vertex ')>0 and len(faces)==raw.count(b'<triangle ')>0
            and faces.max()<len(points),'incomplete 3MF geometry')
    return tm.Trimesh(points,faces,process=False)


def load_plate(path):
    rows={}
    with zipfile.ZipFile(path) as z:
        require(not z.testzip() and len(set(z.namelist()))==len(z.namelist()),'invalid 3MF archive')
        model=ET.fromstring(z.read(MAIN))
        meta=ET.fromstring(z.read(SET))
        require(model.get('unit')=='millimeter' and len(meta.findall('plate'))==1,'expected one millimetre plate')
        definitions={e.get('id'):e for e in model.findall('./{*}resources/{*}object')}
        params={e.get('id'):e for e in meta.findall('object')}
        require(len(definitions)==len(params)==len(model.find('{*}build')) and params.keys()==definitions.keys(),
                'one object per physical part required')
        for inst in model.find('{*}build'):
            i=inst.get('objectid')
            opts=components(params[i])
            name=opts['name']
            part,=params[i].findall('part')
            comp,=definitions[i].findall('./{*}components/{*}component')
            require(inst.get('printable','1')=='1' and name not in rows,'duplicate/disabled part')
            file=comp.get('{'+PROD+'}path').lstrip('/')
            raw=z.read(file)
            require(comp.get('objectid')==part.get('id') and
                    re.search(rb'<object id="([0-9]+)"',raw)[1].decode()==part.get('id'),'wrong child resource')
            sub=components(part)
            offset=np.array([float(sub['source_offset_'+k])for k in 'xyz'])
            position=_rigid(inst)+_rigid(comp)
            mesh=validate_mesh(_read_geometry(raw),name)
            mesh.apply_translation(offset)
            rows[name]=dict(id=i,options=opts,mesh=mesh,translation=position-offset)
        settings=json.loads(z.read(CONFIG))
        version=model.find('./{*}metadata[@name="Application"]').text
    return rows,settings,version


def deviation(a,b):
    """Compare oriented, unscaled meshes. Point-to-triangle distances handle retriangulated tips."""
    if a.faces.shape==b.faces.shape and np.array_equal(a.faces,b.faces) and a.vertices.shape==b.vertices.shape:
        return float(np.linalg.norm(a.vertices-b.vertices,axis=1).max())
    def measure(src,dest):
        # For changed tessellation, compare all vertices and all face centres.
        pts=np.vstack([src.vertices,src.triangles_center])
        dst=np.vstack([dest.vertices,dest.triangles_center])
        dist=cKDTree(dst).query(pts)[0]
        bad=pts[dist>.0001]
        if not len(bad):return float(dist.max())
        tree=cKDTree(dest.triangles_center)
        worst=float(dist[dist<=.0001].max(initial=0))
        for p in np.array_split(bad,math.ceil(len(bad)/512)):
            for count in (16,128,512):
                k=min(count,len(dest.faces))
                idx=tree.query(p,k=k)[1].reshape(-1)
                pp=np.repeat(p,k,axis=0)
                nearest=tm.triangles.closest_point(dest.triangles[idx],pp)
                vals=np.linalg.norm(nearest-pp,axis=1).reshape(-1,k).min(1)
                if count==512 and vals.max()>.0001:
                    # Long thin or densely tessellated faces may have distant centroids.
                    # Fall back to all triangles for the unresolved points. Nothing is
                    # accepted based on a nearest-centroid guess.
                    faces=dest.triangles
                    for j in np.flatnonzero(vals>.0001):
                        lower=np.maximum(0.,np.maximum(faces.min(axis=1)-p[j],p[j]-faces.max(axis=1)))
                        box=faces[np.max(lower,axis=1)<=vals[j]+1e-9]
                        if len(box):
                            exact=tm.triangles.closest_point(box,np.broadcast_to(p[j],(len(box),3)))
                            vals[j]=np.linalg.norm(exact-p[j],axis=1).min()
                if vals.max()<.0001 or count==512:
                    worst=max(worst,float(vals.max()))
                    break
                worst=max(worst,float(vals[vals<=.0001].max(initial=0)))
                p=p[vals>.0001]
            if worst>.05:break
        return worst
    return max(measure(a,b),measure(b,a))


def check_prior(prior,folder,data,cfg):
    """Bind the *actual* previous print job to the reproduced reference geometry."""
    if 'prior_project_sha256' in cfg:
        require(digest(prior)==cfg['prior_project_sha256'],'unexpected original print project')
    rows,settings,version=load_plate(prior)
    require(rows.keys()==data['parts'].keys(),'prior inventory differs')
    checked={}
    for n,p in rows.items():
        old=p['mesh']
        rebuilt=tm.load_mesh(folder/(n+'.stl'))
        # Exported parts may be re-centred after the crown is altered.
        offset=rebuilt.bounds.mean(axis=0)-old.bounds.mean(axis=0)
        require(np.linalg.norm(offset)<.01, f'{n}: unexpected coordinate shift')
        max_distance=deviation(old.copy().apply_translation(offset),rebuilt)
        volume_error=float(abs(old.volume-rebuilt.volume))
        require(max_distance<.005 and volume_error<max(.01,old.volume*2e-5),
                f'prior part {n} differs from reproduction: {max_distance:.6f} mm, {volume_error:.6f} mm3')
        checked[n]=dict(recenter_mm=offset.tolist(),max_distance_mm=max_distance,volume_difference_mm3=volume_error,
                        triangles=len(old.faces),layer_mm=float(p['options'].get('layer_height',settings['layer_height'])))
    return dict(project_sha256=digest(prior),settings_sha256=identity(settings),application=version,parts=checked)


def _parts_xml(n,i,m,center,name,layer):
    ident=str(2*i)
    obj=ET.Element('object',id=ident)
    def meta(e,key,value):
        ET.SubElement(e,'metadata',key=key,value=str(value))
    meta(obj,'name',n)
    if layer is not None:meta(obj,'layer_height',layer)
    meta(obj,'extruder',1)
    ET.SubElement(obj,'metadata',face_count=str(len(m.faces)))
    part=ET.SubElement(obj,'part',id=str(2*i-1),subtype='normal_part',uuid=str(uuid.uuid5(uuid.NAMESPACE_URL,name+'/'+n)))
    meta(part,'name',n)
    meta(part,'matrix','1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1')
    meta(part,'source_file',name)
    meta(part,'source_object_id',i-1)
    meta(part,'source_volume_id',0)
    for k,x in zip('xyz',center):meta(part,'source_offset_'+k,'%.13g'%x)
    ET.SubElement(part,'mesh_stat',face_count=str(len(m.faces)),edges_fixed='0',degenerate_facets='0',
                  facets_removed='0',facets_reversed='0',backwards_edges='0')
    return obj


def _rels(files):
    entries=''.join(f'<Relationship Target="/{f}" Id="rel-{i}" Type="{REL}"/>\n'for i,f in enumerate(files,1))
    return XML+'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'+entries+'</Relationships>'


def _arrange(meshes,bed,gap=15,margin=12):
    # Try shelf packing in both directions, retaining the original Z axis.
    result=[]
    for u,v in [(0,1),(1,0)]:
        order=sorted(meshes,key=lambda n:-meshes[n].extents[v])
        for width in np.arange(bed[u]-2*margin,20,-4):
            lines=[]
            for n in order:
                x,y=meshes[n].extents[[u,v]]
                if x>width:break
                line=next((s for s in lines if s[0]+gap+x<=width),None)
                if line is None:
                    line=[-gap,y,[]]
                    lines.append(line)
                line[0]+=gap+x
                line[2].append((n,x))
            else:
                total=sum(s[1]+gap for s in lines)-gap
                if total>bed[v]-2*margin:continue
                y=(bed[v]-total)/2
                centers={}
                for size,height,parts in lines:
                    x=(bed[u]-size)/2
                    for n,w in parts:
                        centers[n]=np.zeros(2)
                        centers[n][[u,v]]=[x+w/2,y+height/2]
                        x+=w+gap
                    y+=height+gap
                result.append((max(s[0] for s in lines)*total,centers))
    require(result,'no valid single-plate placement at this spacing')
    return min(result,key=lambda x:x[0])[1]


def write_project(file,meshes,settings,version,overrides,bed,layout=None):
    require(meshes and not file.exists(),'empty or existing project')
    require(settings['printer_settings_id'].startswith('Bambu Lab A1 ') and bed==[256,256,256],
            'native project requires an A1 bed')
    require(set(overrides)<=set(meshes),'layer override not in plate')
    centers=_arrange(meshes,bed) if layout is None else layout
    meta=ET.Element('config')
    cuts=ET.Element('objects')
    shapes=[]
    files=[]
    items=[]
    uid=lambda k:str(uuid.uuid5(uuid.NAMESPACE_URL,file.name+'#'+str(k)))
    with zipfile.ZipFile(file,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=4) as z:
        for i,(n,m) in enumerate(meshes.items(),1):
            center=m.bounds.mean(axis=0)
            pos=[*centers[n],center[2]-m.bounds[0,2]]
            path=f'3D/Objects/object_{i}.model'
            files.append(path)
            mat=I+' '+' '.join('%.13g'%a for a in pos)
            shapes.append(f'<object id="{2*i}" p:UUID="{uid(i)}" type="model"><components><component p:path="/{path}" objectid="{2*i-1}" p:UUID="{uid(-i)}" transform="{T}"/></components></object>')
            items.append(f'<item objectid="{2*i}" p:UUID="{uid(n)}" transform="{mat}" printable="1"/>')
            meta.append(_parts_xml(n,i,m,center,file.name,overrides.get(n)))
            ET.SubElement(ET.SubElement(cuts,'object',id=str(i)),'cut_id',id='0',check_sum='1',connectors_cnt='0')
            points=''.join('     <vertex x="%.13g" y="%.13g" z="%.13g"/>\n'%tuple(v)for v in m.vertices-center)
            tris=''.join('     <triangle v1="%d" v2="%d" v3="%d"/>\n'%tuple(f)for f in m.faces)
            z.writestr(path,MODEL+VERSION+f'<resources><object id="{2*i-1}" p:UUID="{uid(path)}" type="model"><mesh><vertices>\n'+points+
                       '</vertices><triangles>\n'+tris+'</triangles></mesh></object></resources><build/></model>')
        title=f'<metadata name="Title">{escape(file.stem)}</metadata>\n'
        z.writestr(MAIN,MODEL+f'<metadata name="Application">{escape(version)}</metadata>\n'+VERSION+title+
                   '<resources>\n'+'\n'.join(shapes)+'</resources>\n'+f'<build p:UUID="{uid(0)}">\n'+'\n'.join(items)+'</build></model>')
        plate=ET.SubElement(meta,'plate')
        for k,v in dict(plater_id='1',plater_name='',locked='false',filament_map_mode='Auto For Flush',gcode_file='').items():
            ET.SubElement(plate,'metadata',key=k,value=v)
        ET.SubElement(meta,'assemble')
        for key,doc in [(SET,meta),('Metadata/cut_information.xml',cuts)]:
            ET.indent(doc)
            z.writestr(key,ET.tostring(doc,encoding='UTF-8',xml_declaration=True))
        z.writestr(CONFIG,json.dumps(settings,indent=2,ensure_ascii=False))
        z.writestr('Metadata/slice_info.config',XML+'<config><header><header_item key="X-BBL-Client-Type" value="slicer"/><header_item key="X-BBL-Client-Version" value="'+escape(version.split('-')[-1])+'"/></header></config>')
        z.writestr('Metadata/filament_sequence.json','{}')
        z.writestr('3D/_rels/3dmodel.model.rels',_rels(files))
        z.writestr('_rels/.rels',_rels([MAIN]))
        z.writestr('[Content_Types].xml',XML+'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
    return inspect_native(file,meshes,settings,overrides,bed)


def inspect_native(path,meshes,settings,overrides,bed):
    rows,actual,_=load_plate(path)
    require(settings==actual and rows.keys()==meshes.keys(),'native project differs from assembly')
    details={}
    for n,item in rows.items():
        m=meshes[n]
        mm=item['mesh']
        require(np.array_equal(m.faces,mm.faces) and np.max(np.abs(m.vertices-mm.vertices))<1e-7,
                f'{n}: plate vertices or faces differ')
        bounds=mm.bounds+item['translation']
        require(abs(bounds[0,2])<1e-5 and bounds[1,2]<=bed[2] and np.all(bounds[0,:2]>=8)
                and np.all(bounds[1,:2]<=np.array(bed[:2])-8),f'{n}: bed contact/bounds')
        height=float(item['options'].get('layer_height',actual['layer_height']))
        require(height==float(overrides.get(n,settings['layer_height'])),'stale layer override')
        details[n]=dict(id=item['id'],layer_mm=height,bounds_mm=bounds.tolist(),
                        stl_to_plate_mm=item['translation'].tolist(),faces=len(mm.faces))
    for x,y in itertools.combinations(details,2):
        a,b=[np.array(details[k]['bounds_mm']) for k in (x,y)]
        require(max((a[0]-b[1])[:2].max(),(b[0]-a[1])[:2].max())>=11.99,'plate too crowded')
    return dict(file=path.name,sha256=digest(path),parts=details,settings_sha256=identity(settings))


def native_slice(plate,studio,template,workspace,dest,density):
    """Re-open the project without replacing saved object-level settings."""
    workspace.mkdir(parents=True)
    dest.mkdir(parents=True)
    slicer.compile_profiles(studio,workspace,template,density=density)
    cmd=[studio,'--datadir',workspace/'data','--debug','2','--arrange','0','--slice','0',
         '--outputdir',workspace,'--export-3mf','check.3mf','--export-settings',
         workspace/'effective.json',plate.resolve()]
    env=dict(os.environ,HOME=str(workspace),XDG_CACHE_HOME=str(workspace/'cache'))
    with (workspace/'slice.log').open('wb') as log:
        res=subprocess.run(cmd,cwd=workspace,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=900)
    require(not res.returncode,'Bambu Studio: '+(workspace/'slice.log').read_text(errors='replace')[-700:])
    ev=slicer.inspect(plate,workspace,template,dest)
    require(ev['model_object_count']==ev['first_layer_model_count'],'missing first-layer model')
    require(not ev['flags'],f'slicer review required: {ev["flags"]}')
    with zipfile.ZipFile(workspace/'check.3mf') as z:
        require(digest(workspace/'plate_1.gcode')==ev['toolpath_sha256'],'toolpath file mismatch')
        meta=ET.fromstring(z.read(SET))
        labels={components(e)['object_id']:int(components(e)['identify_id']) for e in meta.findall('plate/model_instance')}
        names={components(e)['name']:labels[e.get('id')]for e in meta.findall('object')}
        require(len(names)==len(set(names.values()))==ev['model_object_count'],'object labels ambiguous')
    ev['labels']=names
    save(dest/'slice.json',ev)
    return ev
