"""Real spring solids on a shared split. Reverse one pair for assembly kinematics only."""
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from assembly_geometry import EPS, Joint, Solid
from fit45 import optimize
from guard45 import rest_checks, spring_masks
from revision_core import to_mesh, to_solid
from revision_motion import entry_paths


class MultipleD(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        blank=Solid.cube([36,24,16],center=True)
        fixed=blank.translate([0,0,-8])
        moving=blank.translate([0,0,8])
        joints=[]
        for x in (-7,7):
            j=Joint.parse(dict(type='d_peg',diameter_mm=5.,depth_mm=5.4),
                          np.array([x,0,0.]),np.eye(3),1.2)
            fixed,moving,_,row=j.apply(fixed,moving,'bolt')
            joints.append(row)
        cls.rig=dict(parts={n:dict(model_to_stl=np.eye(4).tolist()) for n in ('body','other')},
                     cuts=[dict(parent='body',child='other',origin_mm=[0.,0.,0.],
                                normal=[0.,0.,1.],x_axis=[1.,0.,0.],joints=joints)])
        final,_,cls.report=optimize(cls.rig,{'body':to_mesh(fixed),'other':to_mesh(moving)})
        cls.solids={k:to_solid(v) for k,v in final.items()}

    def fixture(self,reverse):
        rig,report=deepcopy((self.rig,self.report))
        self.assertEqual([r['status'] for r in report['checks']],['applied','applied'])
        solids=self.solids.copy()
        if reverse:
            # The transformed fixture tests an opposing pair in model space, not bed orientation.
            for a,b in (('body','other'),('other','body')):
                solids[a]=(self.solids[a].trim_by_plane([-1,0,0],0)+
                           self.solids[b].trim_by_plane([1,0,0],0).rotate([180,0,0]))
            rig['cuts'][0]['joints'][1]['peg_on']='child'
            r=report['checks'][1]
            r['socket']='body'
            r['local_to_stl']=(np.diag([1,-1,-1,1])@r['local_to_stl']).tolist()
        return rig,report,solids

    def test_rest_and_travel(self):
        for reverse in (False,True):
            with self.subTest(reverse=reverse):
                rig,report,solids=self.fixture(reverse)
                report['checks'].reverse()
                masks=spring_masks(rig,report)
                row,=rest_checks(solids,rig,masks)
                self.assertEqual([p['joint_index'] for p in row['elastic_lands']],[0,1])
                self.assertTrue(all(p['overlap_mm3']>EPS for p in row['elastic_lands']))
                self.assertLessEqual(row['unintended_mm3'],EPS)
                out=entry_paths(SimpleNamespace(data=rig,solid=solids),contact_masks=masks)
                self.assertLessEqual(out['other']['max_external_overlap_after_departure_mm3'],EPS)

    def test_each_land_requires_its_own_preload(self):
        for reverse in (False,True):
            rig,report,solids=self.fixture(reverse)
            masks=spring_masks(rig,report)
            for index in (0,1):
                with self.subTest(reverse=reverse,index=index):
                    bad=solids.copy()
                    bad['other']=bad['other']-masks['other'][index][0]
                    with self.assertRaisesRegex(ValueError,f'joint {index}: no elastic preload'):
                        rest_checks(bad,rig,masks)

    def test_external_collision_still_rejected(self):
        for reverse in (False,True):
            with self.subTest(reverse=reverse):
                rig,report,solids=self.fixture(reverse)
                masks=spring_masks(rig,report)
                solids['other']+=Solid.cube([1,1,1],center=True).translate([0,7,0])
                with self.assertRaisesRegex(ValueError,'unexpected collision'):
                    rest_checks(solids,rig,masks)
                with self.assertRaisesRegex(ValueError,'assembly path'):
                    entry_paths(SimpleNamespace(data=rig,solid=solids),contact_masks=masks)

    def test_duplicate_and_misregistered_land(self):
        rig,report,_=self.fixture(False)
        second=report['checks'][1]
        second['joint_index']=0
        with self.assertRaisesRegex(ValueError,'duplicate'):
            spring_masks(rig,report)
        second['joint_index']=1
        second['local_to_stl'][0][3]-=14.
        with self.assertRaisesRegex(ValueError,'misregistered'):
            spring_masks(rig,report)
        second['socket']='body'
        with self.assertRaisesRegex(ValueError,'owner'):
            spring_masks(rig,report)
