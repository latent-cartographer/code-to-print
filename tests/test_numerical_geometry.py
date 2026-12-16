"""Regression tests for reflected limbs, coplanar CSG residue and socket land motion."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import manifold3d as md
import numpy as np
import trimesh as tm

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from adaptive_scoring import coverage, targets_for
from articulated_ball import _flat_residue, _stud_shell
from articulated_motion import preview_pose
from revision_geometry import validate_displacement


class NumericalContracts(unittest.TestCase):
    def test_stud_single_kept(self):
        original=md.Manifold.cube([2.,2.,2.])
        actual,note=_stud_shell(original)
        self.assertIs(actual,original)
        self.assertIsNone(note)

    def test_only_flat_tetra_at_roundoff_can_be_removed(self):
        body=md.Manifold.cube([1.,1.,1.])
        small=md.Manifold.tetrahedron().scale([.1,.12,1.e-15]).translate([1.,3.,11.])
        self.assertTrue(_flat_residue(small))
        actual,note=_stud_shell(body+small)
        self.assertEqual(note['faces'],4)
        self.assertLess(abs(note['signed_mm3']),1.e-12)
        self.assertEqual(len(actual.decompose()),1)
        self.assertEqual(actual.bounding_box(),body.bounding_box())
        self.assertAlmostEqual(actual.volume(),body.volume(),places=14)
        self.assertAlmostEqual(actual.surface_area(),body.surface_area(),places=14)

    def test_real_chip_and_thin_disc_are_rejected(self):
        body=md.Manifold.cube([1.,1.,1.])
        self.assertFalse(_flat_residue(md.Manifold.cube((.1,.1,.001)).scale([1,1,0])))
        for residual in (md.Manifold.tetrahedron().scale([.002,.002,1.e-8]),
                         md.Manifold.tetrahedron().scale([.1,.12,.03]),
                         md.Manifold.tetrahedron().scale([2.,2.,0.]),
                         md.Manifold.cube((.1,.1,1.e-8))):
            self.assertFalse(_flat_residue(residual))
            with self.assertRaisesRegex(ValueError,'multiple shells'):
                _stud_shell(body+residual.translate([5,5,5]))
        with self.assertRaisesRegex(ValueError,'multiple shells'):
            _stud_shell(body+body.translate([4,0,0])+body.translate([0,6,0]))

    def test_lands_only_consider_incident_faces_and_require_gain(self):
        # A remote collinear triangle must still pass the full later STL QA.
        solid=tm.creation.box([2,2,2])
        other=tm.Trimesh([[10,0,0],[11,0,0],[12,0,0]],[[0,1,2]],process=False)
        raw=tm.util.concatenate([solid,other])
        mask=np.zeros(len(raw.vertices),bool);mask[:8]=True
        new=raw.copy();new.vertices[mask]*=1.02
        validate_displacement(raw,new,mask)
        new.vertices[-1,0]+=.0001
        with self.assertRaisesRegex(ValueError,'outside'):
            validate_displacement(raw,new,mask)
        with self.assertRaisesRegex(ValueError,'invalid contact'):
            validate_displacement(raw,raw,mask)

    def test_folded_land_rejected_even_with_positive_volume_gain(self):
        raw=tm.creation.box([2,2,2]); new=raw.copy()
        new.vertices*=2
        new.vertices[[0,1]]=new.vertices[[1,0]]
        self.assertGreater(new.volume,raw.volume)
        with self.assertRaisesRegex(ValueError,'invalid contact'):
            validate_displacement(raw,new,np.ones(len(raw.vertices),bool))

    def test_default_shoulder_targets_reflect(self):
        neg,pos=(targets_for('upper_arm_'+side+'_x')for side in ('neg','pos'))
        self.assertEqual(pos['X'],[-neg['X'][1],-neg['X'][0]])
        for axis in ('Y','Z'): self.assertEqual(pos[axis],neg[axis])
        def stock(x):return dict(X=x,Y=[-19,18],Z=[-90,90])
        self.assertAlmostEqual(coverage(pos,stock([-19,18])),coverage(neg,stock([-18,19])))

    def test_demo_follows_arm_but_stronger_asymmetric_range_wins(self):
        def demonstration(side,lo=-90):
            report={'motion':[dict(child=name,axes=[dict(label='Z',min_deg=lo,max_deg=90)])
                              for name in ('head','upper_arm_'+side+'_x','hand_'+side+'_x')]}
            with patch('articulated_motion.check_pose',side_effect=lambda a,r,q:q):
                return [r['Z']for r in preview_pose(None,report).values()]
        self.assertEqual(demonstration('neg'),[32,36,36])
        self.assertEqual(demonstration('pos'),[-32,-36,-36])
        self.assertEqual(demonstration('pos',-40),[32,36,36])


if __name__=='__main__':unittest.main()
