"""Controls for the new readback checks, independent of any printed model."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np
from scipy.spatial.transform import Rotation
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from guard45 import motion_guard
from motion46 import _euler, _first_hits, _travel_bound, diagnose, trajectory
from revision_motion import Screen, matrices, pose_evidence, required_path, test_grid as grid


def scene(kind, center, tip=(20., 0., 0.)):
    def box(where):
        return tm.creation.box([.1]*3).apply_translation(where)
    models = {'body':box(center), 'tool':box(tip)}
    parts = {n:dict(model_to_stl=np.eye(4).tolist()) for n in models}
    cut = dict(parent='body', child='tool', origin_mm=[0,0,0], normal=[0,0,1],
               joints=[dict(type=kind, center_mm=[0,0,0], diameter_mm=3.)])
    return models, dict(parts=parts, cuts=[cut], source_sha256='anonymous')


class MotionChecks(unittest.TestCase):
    def test_linear_anchors_and_non_linear_planner_rejected(self):
        models, rig = scene('swivel', [-100, 0, 0])
        s = Screen(models, rig)
        target = {'tool':{'Z': 3.7}}
        anchors = required_path(rig, target, 1.)
        with patch('motion46.matrices', wraps=matrices) as replay:
            path = trajectory(s, target, .4)
            actual = replay.call_args.args[1]['tool']
            np.testing.assert_array_equal(actual[::path['subdivisions']], anchors['tool'])
        anchors['tool'][1,2] = -2.
        with patch('motion46.required_path', return_value=anchors):
            with self.assertRaisesRegex(ValueError, 'nonlinear joint path'):
                trajectory(s, target, .4)

    def test_free_pin_follows_moving_parent_and_contributes_to_bound(self):
        models, rig = scene('swivel', [-100, 0, 0])
        models.update(tip=tm.creation.box([1.]*3).apply_translation([22.,0,0]),
                      pin=tm.creation.box([1.]*3).apply_translation([80.,0,0]))
        rig['parts'].update(tip={},pin={})
        rig['cuts'].append(dict(parent='tool',child='tip',joints=[dict(type='dowel',pin='pin')]))
        target = {'tool':{'Z':10.}}
        transforms = matrices(rig, required_path(rig, target, 1.), euler=True)
        np.testing.assert_array_equal(transforms['pin'], transforms['tool'])
        self.assertFalse(np.array_equal(transforms['pin'], transforms['body']))
        self.assertGreaterEqual(_travel_bound(Screen(models, rig), target), np.radians(10)*80)

    def test_half_step_hit_between_two_clear_samples(self):
        tip = [20.,0.,0.]
        fixed = Rotation.from_euler('Z',.5,degrees=True).apply(tip)
        models, rig = scene('swivel', fixed, tip)
        screen = Screen(models, rig)
        target = {'tool':{'Z':1.}}
        old = pose_evidence(screen, target, 1., {'density_g_cm3':1.24})
        self.assertEqual(old['samples'], 2)
        path = trajectory(screen, target, .4)
        self.assertEqual(path['status'], 'review')
        self.assertEqual((path['samples'],path['blocked']), (3,1))
        self.assertEqual(path['first_hit']['pair'], ['body','tool'])
        self.assertEqual(path['first_hit']['fraction'], .5)
        self.assertEqual(path['first_hit']['angles_deg']['tool'], [0.,0.,.5])

    def test_adaptive_bound_includes_child_motion_and_never_overclaims(self):
        models, rig = scene('swivel', [-100,0,0])
        models['end'] = tm.creation.box([1.]*3).apply_translation([60,0,0])
        rig['parts']['end'] = {}
        rig['cuts'].append(dict(parent='tool', child='end', normal=[0,0,1], origin_mm=[20,0,0],
                                joints=[dict(type='swivel', center_mm=[20,0,0])]))
        screen = Screen(models, rig)
        target = {'tool':{'Z':5.}, 'end':{'Z':5.}}
        # Outer pivot moves the entire 60 mm chain. Inner pivot adds 40 mm.
        self.assertGreaterEqual(_travel_bound(screen,target), np.radians(5)*100)
        path = trajectory(screen,target,.4)
        self.assertEqual(path['status'], 'sampled_clear')
        self.assertEqual((path['samples']-1)%(path['base_samples']-1), 0)
        self.assertLessEqual(path['point_travel_bound_mm'], .4)
        self.assertLess(path['max_step_deg'], 1.)
        with patch('motion46.MAX_INTERVALS', 10):
            limited = trajectory(screen,target,.4)
        self.assertEqual(limited['status'], 'review')
        self.assertEqual(limited['blocked'], 0)
        self.assertGreater(limited['point_travel_bound_mm'], .4)
        with self.assertRaises(ValueError):
            trajectory(screen,target,0.)

    def test_true_single_joint_hit_and_smaller_replayed_command(self):
        tip = [0.,0.,20.]
        fixed = Rotation.from_euler('X',12,degrees=True).apply(tip)
        models, rig = scene('ball', fixed, tip)
        screen = Screen(models, rig)
        angles = {'tool':np.array([[0.,8.,0.],[0.,12.,0.],[0.,12.,0.]])}
        groups = {'tool':slice(0,2),'combined':slice(-1,None)}
        hits = {}
        bad, report = grid(screen,angles,groups,first_hits=hits)
        self.assertEqual(bad.tolist(), [False,True,True])
        self.assertEqual(report['passed'], 1)
        dx = diagnose(screen,angles,groups,bad,hits,.4)
        self.assertEqual(dx['first_hits'], [dict(pair=['body','tool'],blocked=2,
                                                groups={'tool':1,'combined':1})])
        (option,) = dx['alternatives']
        self.assertEqual(option['sample'], 1)
        self.assertLess(option['suggested_tilt_deg'], option['blocked_tilt_deg'])
        motion = required_path(rig,option['angles_deg'],option['max_step_deg'])
        self.assertFalse(screen.evaluate(matrices(rig,motion,euler=True),exact=True)[0].any())
        # A clear endpoint reached through a collision cannot be recommended.
        with patch('motion46.trajectory',return_value={'status':'review'}):
            self.assertFalse(diagnose(screen,angles,groups,bad,hits,.4)['alternatives'])
        # Classification is independent of advice. Neither alters the source mask.
        self.assertEqual(bad.tolist(), [False,True,True])
        with self.assertRaisesRegex(ValueError,'collision evidence'):
            _first_hits({1:('body','tool')},groups,bad)

    def test_joint_local_polar_conversion_on_oblique_pivot(self):
        _, rig = scene('ball', [-100,0,0])
        rig['cuts'][0]['normal'] = [.2,-.8,.4]
        rig['cuts'][0]['joints'][0]['center_mm'] = [4.,-2.,10.]
        polar = [133.,17.,-21.]
        command = {'tool':_euler(*polar)}
        path = matrices(rig,required_path(rig,command,1.),euler=True)
        goal = matrices(rig,{'tool':np.array([polar])})
        np.testing.assert_allclose(path['tool'][-1],goal['tool'][0],atol=1.e-10)

    def test_static_hardware_and_missing_targets(self):
        models, rig = scene('hinge', [-100,0,0])
        def guard(enabled,cut_rig=rig):
            return motion_guard(None,cut_rig,models,dict(checks=[]),{}, {}, v46=enabled)
        self.assertNotIn('trajectory',guard(False))
        self.assertEqual(guard(True)['trajectory']['status'],'review')
        self.assertEqual(guard(True,dict(rig,cuts=[]))['trajectory']['status'],'not_applicable')
        rig['cuts'][0]['joints'][0]['type']='swivel'
        with patch('guard45.entry_paths',return_value={}):
            self.assertIn('missing target',guard(True)['review'])
        self.assertEqual(trajectory(Screen(models,rig),{'tool':{'Z':0.}},.4)['status'],
                         'not_applicable')


if __name__ == '__main__':
    unittest.main()
