"""Default first-surface audit for all candidates; design-specific limits live in revision profiles."""
from __future__ import annotations

import numpy as np
import trimesh as tm
from compare_kits import master_files
from revision_core import read,save,read_scene,joints,local_shas,digest
from visible_surface import evaluate,triangles


def compare_candidates(root):
    """Run on the delivered float32 geometry, after planning and before ranking."""
    src,_,_=master_files(root)
    mother=tm.load_mesh(src).triangles.astype('f')
    result={}
    for folder in sorted((root/'kits').iterdir()):
        if not (folder/'motion_report.json').is_file():continue
        data=read(folder/'assembly.json')
        balls={n:dict(region_mm=round(c['joints'][0]['diameter_mm']*2.5,3))
               for n,c in joints(data).items() if c['joints'][0]['type']=='ball'}
        if not balls:continue
        # These are review triggers, not tolerances, and do not clear any experimental design for printing.
        cfg=dict(ball_joints=balls,pitch_mm=.08,depth_mm=.50,views_deg=[-30,0,30],
                 max_loss_pct=10.,max_add_pct=.5)
        observed={}
        scene=triangles(read_scene(folder,data))
        for n,row in balls.items():
            try:
                ev,_=evaluate(mother,scene,data,dict(cfg,ball_joints={n:row}))
                observed[n]=ev['regions'][n]
            except ValueError as exc:
                observed[n]=dict(passed=False,reason=str(exc))
        result[folder.name]=dict(regions=observed,configuration=cfg,
            status='review' if any(not r['passed'] for r in observed.values())else 'within_review_limits',
            parts=local_shas(folder,data))
    save(root/'visible-screen.json',dict(master_sha256=digest(src),designs=result))
    return result


def verify_candidates(root):
    """Reject an initial visual screen copied from an earlier batch."""
    from assembly_geometry import require
    report=read(root/'visible-screen.json')
    require(report['master_sha256']==digest(master_files(root)[0]),'stale visual evidence')
    expected={}
    for folder in sorted((root/'kits').iterdir()):
        if not (folder/'motion_report.json').is_file():continue
        data=read(folder/'assembly.json')
        balls={n for n,c in joints(data).items() if c['joints'][0]['type']=='ball'}
        if not balls:continue
        row=report['designs'][folder.name]
        require(set(row['regions'])==balls and local_shas(folder,data)==row['parts'],
                'candidate screen does not match its STLs')
        expected[folder.name]='review' if any(not r['passed'] for r in row['regions'].values()) else 'within_review_limits'
        require(expected[folder.name]==row['status'],'surface review result mismatch')
    require(set(expected)==set(report['designs']),'unexpected visual candidates')
    return expected
