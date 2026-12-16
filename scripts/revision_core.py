"""Common data contracts for local revision studies. No user model is built into the skill."""
from __future__ import annotations

import ctypes
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import manifold3d as md
import numpy as np
import trimesh as tm

from assembly_geometry import Solid, check_part, frame, keys, number, positive, require, vector
from slice_check import ROOT, digest, read, save


def identity(data):
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False,
                     separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


@lru_cache
def backend():
    """Compile the two small deterministic CPU kernels from this installation only."""
    compiler = shutil.which('clang++') or shutil.which('g++')
    require(compiler, 'revision comparison requires a C++17 compiler')
    src = ROOT/'scripts/native'
    with tempfile.TemporaryDirectory(prefix='ctp43-build-') as d:
        out = Path(d)/'revision.so'
        subprocess.run([compiler, '-std=c++17', '-O3', '-fPIC', '-pthread',
                        '-dynamiclib' if sys.platform == 'darwin' else '-shared',
                        src/'depth.cpp', src/'overlap.cpp', '-o', out], check=True)
        lib = ctypes.CDLL(str(out))
    p, n = ctypes.c_void_p, ctypes.c_int
    for name, args, result in [('rasterize', [p,n,p,n], None), ('make_mesh', [p,n], p),
                               ('drop', [p], None), ('batch', [p,p,p,n,p,n], None)]:
        func = getattr(lib, name)
        func.argtypes, func.restype = args, result
    return lib


def validate_spec(cfg):
    keys(cfg, ['schema','design','ball_joints','external_gap_mm','depth_mm','pitch_mm',
               'views_deg','max_loss_pct','max_add_pct','max_shift_mm','tilt_deg',
               'bearing_step_deg','twist_step_deg','random_poses','seed','pose_test'],
         ['source_sha256','prior_project_sha256','layer_overrides','previous_trial','swivels','camera_center_xy_mm'])
    require(cfg['schema']==1 and cfg['design'].isascii() and cfg['design'].isalnum(),
            'invalid revision schema or reference kit')
    require(isinstance(cfg['ball_joints'],dict) and cfg['ball_joints'], 'select at least one ball')
    for k in ('source_sha256','prior_project_sha256'):
        if k in cfg:
            require(isinstance(cfg[k],str) and len(cfg[k])==64 and all(c in '0123456789abcdef' for c in cfg[k]),
                    'invalid project digest')
    if 'camera_center_xy_mm' in cfg:
        vector(cfg['camera_center_xy_mm'],2,'camera centre')
    for n,v in cfg.get('layer_overrides',{}).items():
        require(.08<=number(v,n)<=.24,'invalid layer height')
    for name, row in cfg['ball_joints'].items():
        keys(row,['region_mm'],['land_gap_mm','label'])
        require(2 <= positive(row['region_mm'],name) <= 60, 'invalid inspection area')
        if 'land_gap_mm' in row:
            require(0 <= number(row['land_gap_mm'],name) <= .35, 'invalid land gap')
    for name, row in cfg.get('swivels',{}).items():
        keys(row,['tip_growth_mm','crest_back_mm'],['label'])
        require(0 <= number(row['tip_growth_mm'],name) <= .12 and
                0 <= number(row['crest_back_mm'],name) <= .4,'invalid swivel adjustment')
    for name,row in cfg.get('previous_trial',{}).items():
        keys(row,['shift_mm','outer_mm'])
        require(name in cfg['ball_joints'] and np.linalg.norm(vector(row['shift_mm'],3,name))<=cfg['max_shift_mm']
                and .1<positive(row['outer_mm'],name)<=cfg['ball_joints'][name]['region_mm'],
                'invalid trial centre/radius')
    for k in ['bearing_step_deg','twist_step_deg','random_poses','seed']:
        require(type(cfg[k]) is int and cfg[k]>=0, 'invalid grid parameter')
    require(5 <= cfg['bearing_step_deg'] <= 90 and 5<=cfg['twist_step_deg']<=90
            and cfg['random_poses']<=50000,'unsupported grid size')
    for key,lo,hi in [('pitch_mm',.02,.5),('external_gap_mm',.15,.8),('depth_mm',.05,3.),
                      ('max_loss_pct',0,100),('max_add_pct',0,100),('max_shift_mm',0,5)]:
        require(lo<=number(cfg[key],key)<=hi,'invalid '+key)
    for k,lo,hi in [('tilt_deg',.1,65),('views_deg',-180,180)]:
        vals=cfg[k]
        require(isinstance(vals,list) and 0<len(vals)<=40 and len(set(vals))==len(vals)
                and all(lo<=number(v,k)<=hi for v in vals),'invalid '+k)
    require(0 in cfg['views_deg'],'include front view')
    require(max(r['region_mm'] for r in cfg['ball_joints'].values())*2/cfg['pitch_mm']<=3200,
            'inspection grid exceeds 3200 pixels per edge')
    from posture import validate_protocol
    validate_protocol(cfg['pose_test'])


def to_mesh(solid):
    buf = solid.to_mesh64()
    return tm.Trimesh(buf.vert_properties[:,:3],buf.tri_verts,process=False)


def to_solid(mesh):
    solid = Solid(md.Mesh64(np.array(mesh.vertices),np.array(mesh.faces,dtype=np.uint64)))
    require(solid.status()==md.Error.NoError, 'mesh is not an oriented manifold')
    return solid


def validate_mesh(mesh,name):
    require(mesh.is_volume and mesh.body_count == 1 and len(mesh.faces)>0 and
            np.isfinite(mesh.vertices).all() and mesh.area_faces.min()>0,f'{name}: damaged print mesh')
    return mesh


def read_scene(folder, data=None):
    if data is None:
        data=read(folder/'assembly.json')
    return {n:validate_mesh(tm.load_mesh(folder/(n+'.stl')),n).apply_transform(
                np.linalg.inv(p['model_to_stl'])) for n,p in data['parts'].items()}


def joints(data):
    return {c['child']:c for c in data['cuts'] if c['joints'][0]['type'] in ('ball','swivel','hinge')}


def local_frame(cut):
    axes = np.eye(4)
    axes[:3,:3] = frame(cut)
    axes[:3,3] = cut['joints'][0]['center_mm']
    return axes


def local_shas(folder, data):
    return {n:digest(folder/(n+'.stl')) for n in data['parts']}


def transforms(data):
    return dict(parts={n:p['model_to_stl'] for n,p in data['parts'].items()},
                joints={n:dict(parent=c['parent'],type=c['joints'][0]['type'],
                               cut=c['origin_mm'],center=c['joints'][0]['center_mm'],
                               axes=frame(c).tolist()) for n,c in joints(data).items()})
