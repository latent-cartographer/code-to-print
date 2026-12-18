"""Final release gates, including a wide sole crossing the STL volume threshold."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import a1_project as ap
from delivery45 import reviews
from guard45 import base_guard
from master_qc import readback_floor
from motion46 import verify_motion_evidence
from physical_review import standing_screen
from report46 import standing_html, motion_html
from slice_check import save
from standing46 import delivered_standing, standing_issues
from workflow import verify_verdict


def box(size, center):
    return tm.creation.box(size).apply_translation(center)


class StandingGate(unittest.TestCase):
    def setUp(self):
        self.models={name:box([4,8,10],[x,0,5]) for name,x in [('shin_neg_x',-8),('shin_pos_x',8)]}
        self.task=dict(stance='biped',workflow='4.6')
        self.ok={'main':dict(flags=[],paths='passed')}

    def screen(self, lift=0., stance='biped'):
        transforms={n:np.eye(4) for n in self.models}
        transforms['shin_pos_x'][2,3]=lift
        parts={n:dict(model_to_stl=np.eye(4)) for n in self.models}
        return standing_screen(self.models,parts,transforms,stance)

    def issues(self, screen):
        return reviews(self.task,dict(review=[]),dict(standing=screen,base={'status':'passed'}),self.ok)

    def test_unloaded_base_and_spares_have_no_vote(self):
        rig=dict(cuts=[],parts={n:dict(model_to_stl=np.eye(4)) for n in self.models})
        placed=dict(self.models,base=box([200]*3,[0,500,0]),pin__B=box([200]*3,[0,300,20]))
        result=delivered_standing(rig,placed,{},'biped')
        self.assertEqual(self.screen(),result)
        self.assertEqual(self.issues(result),[])
        self.assertEqual(result['rest']['margin_mm'],4)

    def test_fixed_assembly_cannot_move_a_single_member(self):
        rig=dict(cuts=[],parts={n:dict(model_to_stl=np.eye(4)) for n in self.models})
        transforms={n:np.eye(4) for n in self.models}
        transforms['shin_pos_x'][1,3]=2.5
        with self.assertRaisesRegex(ValueError,'fixed assembly'):
            delivered_standing(rig,self.models,dict(transforms=transforms),'biped')

    def test_only_pose_fails_and_base_does_not_waive_it(self):
        s=self.screen(.25)
        self.assertEqual(s['pose']['margin_mm'],-6.)
        self.assertEqual(s['pose']['status'],'insufficient_contact')
        issues=self.issues(s)
        self.assertEqual(len(issues),1)
        self.assertIn('目标姿态',issues[0])
        page=standing_html(s,True)
        for label in ['+4.000 mm','-6.000 mm','建议使用配套底座','目标姿态']:
            self.assertIn(label,page)

    def test_nominal_contact_and_sensitivity(self):
        s=self.screen()
        self.models['body']=box([20,40,20],[0,15,20])
        self.assertEqual(len(self.issues(self.screen())),2)
        for status in ('sensitive','unknown','outside','insufficient_contact'):
            with self.subTest(status=status):
                cut=copy.deepcopy(s)
                cut['rest']['status']=status
                self.assertEqual(len(self.issues(cut)),1)
        s['rest']['margin_mm']=0
        self.assertEqual(len(self.issues(s)),1)
        s['rest']['margin_mm']=None
        self.assertIn('未确定',self.issues(s)[0])
        s['physically_verified']=True
        with self.assertRaises(ValueError):self.issues(s)

    def test_wrong_requirement_rejected_legacy_verdict_preserved(self):
        for mode in ('handheld','stand'):
            s=self.screen(.25,mode)
            self.assertEqual(standing_issues(s),[])
            self.assertIn('不要求独立站立',standing_html(s,False))
            with self.assertRaises(ValueError):self.issues(s)
        self.assertTrue(standing_issues(self.screen(stance='quadruped')))
        with self.assertRaises(ValueError):reviews(self.task,dict(review=[]),{},self.ok)
        self.assertEqual(reviews({'workflow':'4.5'},dict(review=[]),{},self.ok),[])

    def test_unclassified_shape_blocked_with_successful_slicing(self):
        from morphology import policy
        from route44 import independent
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            route=policy({'family':'unclassified'})
            task=dict(self.task,requested=['auto'],goals=route['goals'],stance=route['stance'],
                      stages=dict(uncut=False,fixed=False,adaptive=False))
            independent(root,task,route,True)
            s=self.screen(stance=task['stance'])
            self.assertEqual(standing_issues(s),[])
            issues=reviews(task,dict(review=[]),dict(standing=s),self.ok)
            self.assertEqual(issues,['motion: '+route['reason']])
            self.assertIn('支撑方式待复核',standing_html(s,True,uncertain=True))
            self.assertEqual(task['goal_status']['fixed']['state'],'review')

    def test_stage_is_partial_and_never_approves_physical_tests(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'delivery').mkdir()
            save(root/'delivery/summary.json',{'schema':2})
            (root/'routing.json').touch()
            task=dict(self.task,version='4.6.0',delivery_requested=True,requested=['auto'],printed=False)
            release=dict(version='4.6.0',delivery={'status':'review'},production_ready=False,status='partial',
                         physical_fit='pending',toolpath_review='pending')
            verify_verdict(root,task,release)
            for version in ('4.4','4.5',None):
                with self.assertRaisesRegex(ValueError,'version'):
                    verify_verdict(root,dict(task,workflow=version),release)
            with self.assertRaisesRegex(ValueError,'schema'):
                verify_verdict(root,dict(task,workflow='4.5',version='4.5.0'),dict(release,version='4.5.0'))
            for field,value in [('status','experimental'),('production_ready',True),('physical_fit','passed')]:
                with self.assertRaises(ValueError):verify_verdict(root,task,dict(release,**{field:value}))
            with self.assertRaises(ValueError):verify_verdict(root,dict(task,delivery_requested=False),release)


class BedPlane(unittest.TestCase):
    def test_only_real_horizontal_stl_rounding_is_accepted(self):
        nominal=11.8
        rounded=np.float32(nominal)
        higher=float(np.nextafter(rounded,np.float32(12.)))
        def deck(z):
            return box([75,75,z],[0,0,z/2])
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'master').mkdir()
            save(root/'master/effective_spec.json',dict(display_base=dict(
                height_mm=14,foot_socket_depth_mm=2.2,foot_socket_clearance_xy_mm=.25)))
            sole={'body':box([40,30,6],[0,0,3])}
            z=float(rounded)
            save(root/'task.json',dict(workflow='4.5'))
            with self.assertRaisesRegex(ValueError,'collides'):base_guard(root,sole,deck(z))
            save(root/'task.json',dict(workflow='4.6'))
            self.assertEqual(base_guard(root,sole,deck(z))['seat_z_mm'],z)
            # Round trip a 3MF, whose centred coordinates are printed with 13 digits.
            project=root/'feet.3mf'
            opts=dict(printer_settings_id='Bambu Lab A1 0.4 nozzle',layer_height='.12')
            ap.write_project(project,{'deck':deck(z)},opts,'BambuStudio-02.09.00',{},[256]*3)
            actual=ap.load_plate(project)[0]['deck']['mesh']
            self.assertEqual(base_guard(root,sole,actual)['seat_z_mm'],actual.bounds[1,2])
            self.assertEqual(readback_floor(deck(higher),nominal),nominal)
            with self.assertRaisesRegex(ValueError,'collides'):base_guard(root,sole,deck(higher))
            with self.assertRaisesRegex(ValueError,'collides'):base_guard(root,sole,deck(11.81))


class PathVerdict(unittest.TestCase):
    def test_fast_gate_requires_coverage_and_surface_counts(self):
        path=dict(status='sampled_clear',samples=3,base_samples=2,subdivisions=2,blocked=0,
                  first_hit=None,reason='',max_step_deg=.5,point_travel_bound_mm=.3,requested_pitch_mm=.4)
        grid=dict(passed=1,samples=2,lost=0,alternatives=[],first_hits=[dict(
            pair=['body','neck'],blocked=1,groups={'neck':1})])
        rig=dict(cuts=[dict(child='neck',parent='body',joints=[dict(type='ball')])],
                 parts={'body':{},'neck':{}})
        pose=dict(angles_deg={'neck':{'Z':1}})
        report=dict(trajectory=path,target=dict(pose,samples=2),motion={'grid':grid},static={'A':[]})
        verify_motion_evidence(report,rig,pose)
        self.assertIn('首碰零件',motion_html(report))
        for change in [dict(status='review',reason='collision'),dict(samples=1),dict(status='not_applicable'),
                       dict(point_travel_bound_mm=2.),dict(blocked=1)]:
            with self.assertRaises(ValueError):
                verify_motion_evidence(dict(report,trajectory=dict(path,**change)),rig,pose)
        grid['first_hits']=[]
        with self.assertRaises(ValueError):verify_motion_evidence(report,rig,pose)
