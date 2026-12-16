"""Behavioural contracts for shape-driven recutting, retention and failure handling."""
from pathlib import Path
import sys
import tempfile
import unittest

import manifold3d as md
import numpy as np
import trimesh as tm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from adaptive_planner import support_constraints
from automatic_seams import (automatic, clearance, planning_preferences, profile, raw_only,
                             reference_profile, verify_automatic)
from clearance_relief import _cutter, _nearby, measure, rotations, witnesses
from master_qc import resolve_deck_voids
from pose_challenge import Suite, challenge, verify_recovered
from revision_core import digest, save, read
from revision_motion import Screen, matrices, retained
from revision_study import NoCandidate
from seam_repair import (Retry, describe_failure, different_links, local_frontier,
                         outer_contact, profile_token)
from seam_preview import cameras, posed


def link(n, parent, kind, x=0., d=6.):
    return dict(child=n, parent=parent, normal=[0,0,1], x_axis=[1,0,0], origin_mm=[x,0,0],
                joints=[dict(type=kind,diameter_mm=d,center_mm=[x,0,0],center_offset_mm=1.7,
                             radial_clearance_mm=.18)])


def rig():
    return dict(source_sha256='f9a6'*16,parts=['body','a','b','c','z'],cuts=[link('a','body','ball'),
                link('b','a','ball',7,8.),link('c','b','swivel',10),link('z','a','d_peg',6)])


def loss(i=0,r=9.):
    return dict(sample=i,intersections=[dict(pair=['a','b'],overlap_mm3=.003,outer_contact_mm=r)])


def proposal(r=8.):
    return dict(outer_mm=r,shift_mm=[0,0,0])


class Local(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d=Path(d.name)


class Defaults(Local):
    def kit(self):
        folder=self.d/'kits/Free'
        folder.mkdir(parents=True)
        save(folder/'assembly.json',rig())
        save(folder/'plan.json',dict(nozzle_mm=.4, process=dict(layer_height_mm=.12),cuts=rig()['cuts']))
        save(folder/'preferences.json',dict(allow_hardware=False,material='PLA'))
        return folder

    def test_user_priorities_win(self):
        self.assertEqual(planning_preferences(dict(profile='economy',allow_hardware=True,static_supports=False),'biped'),{})
        self.assertTrue(planning_preferences(dict(required={'foo':'hinge'}),'biped')['allow_hardware'])
        self.assertFalse(planning_preferences({},'stand')['static_supports'])
        self.assertNotIn('profile',planning_preferences({'weights':{}},'biped'))

    def test_only_present_and_unrequested_supports(self):
        names={'head','shin_l','shin_r','lower'}
        cfg=dict(static_supports=True,required={'lower':'ball'})
        self.assertEqual(support_constraints(cfg,names,{'shin_l':{'Z':3}}),{'shin_r':'fixed'})
        for k in ('targets','holding_evidence','holding_nmm'):
            self.assertEqual(support_constraints({**cfg,k:{'shin_l':{}}},names,{}),{'shin_r':'fixed'})
        self.assertEqual(support_constraints(cfg,{'shin_l','lower'},{}),{})
        self.assertEqual(support_constraints({},names,{}),{})

    def test_new_dimensions_are_derived(self):
        k=self.kit()
        p=profile(k,'a'*64)
        self.assertEqual(set(p['ball_joints']),{'a','b'})
        self.assertEqual(p['ball_joints']['b']['region_mm'],20)
        self.assertLess(p['ball_joints']['a']['land_gap_mm'],.18)
        self.assertEqual(p['seed'],int('f9a6f9a6',16))
        self.assertNotIn('previous_trial',p)
        for field in ('nozzle_mm','process'):
            plan=read(k/'plan.json')
            plan[field]=.6 if field=='nozzle_mm' else {'layer_height_mm':.24}
            self.assertGreater(clearance(plan,{}),p['external_gap_mm'])
        ref=reference_profile({'seam_mode':'auto'},p)
        self.assertNotIn('land_gap_mm',ref['ball_joints']['a'])
        self.assertIn('land_gap_mm',reference_profile({'seam_mode':'explicit'},p)['ball_joints']['a'])
        save(k/'preferences.json',dict(allow_hardware=False,material='PLA',radial_clearance_mm=.24))
        self.assertNotIn('land_gap_mm',profile(k,'a'*64)['ball_joints']['a'])

    def test_unsupported_review_and_strict_mode(self):
        k=self.kit()
        a=rig()
        a['cuts'][0]['joints'][0]['type']='hinge'
        save(k/'assembly.json',a)
        save(self.d/'search.json',{'completed':['Free']})
        t=dict(seam_mode='auto',source_sha256='c'*64)
        save(self.d/'task.json',t)
        self.assertIsNone(automatic(self.d,self.d))
        self.assertFalse((self.d/'revision').exists())
        self.assertEqual(verify_automatic(self.d)['status'],'review')
        save(self.d/'task.json',{**t,'seam_mode':'require'})
        with self.assertRaises(NoCandidate):automatic(self.d,self.d)

    def test_new_run_rejects_previous_project(self):
        save(self.d/'task.json',dict(seam_mode='auto',prior_sha256='a'*64))
        with self.assertRaises(ValueError):automatic(self.d,self.d)

    def test_raw_is_a_claim_about_design_inputs(self):
        t=dict(input='foo.glb',input_names=['foo.glb'])
        self.assertTrue(raw_only(t))
        for item in [dict(recipe={'N':{}}),dict(pose={}),dict(input_names=['foo.glb','old.json']),
                     dict(prior_sha256='c'*64),dict(historical_views_sha256='b'*64)]:
            self.assertFalse(raw_only({**t,**item}))


class RetryTests(unittest.TestCase):
    def test_path_scope_not_common_ancestor(self):
        a=rig()
        self.assertEqual(different_links(a,'z','c'),['b'])
        self.assertEqual(different_links(a,'body','c'),['a','b'])
        self.assertEqual(different_links(a,'b','c'),[])
        self.assertEqual(describe_failure(dict(path_intersections=loss()['intersections']),a),('motion',['b']))

    def test_keep_only_unaffected_links_for_combination(self):
        def score(a,b,kind):
            return dict(profile={'a':proposal(a+6),'b':proposal(b+6)},status=kind,
                visible=dict(regions={n:dict(percent=dict(retreated=i,added=0)) for n,i in [('a',a),('b',b)]}))
        ev=score(.75,.3,'rejected')
        ev['challenge']=dict(lost_poses=[loss()])
        report={'spherical':score(1.,1.2,'eligible'),'inset':ev}
        sample,trace=local_frontier(report,rig())
        self.assertEqual(trace['sources'],{'b':'spherical','a':'inset'})
        self.assertEqual(sample['b'],proposal(7.2))
        ev['violations']=['b exceeds limit']
        self.assertIsNone(local_frontier(report,rig()))

    def test_nonzero_contacts_select_bounded_new_boundary(self):
        opts={'spherical':{'b':proposal()}}
        cfg=dict(external_gap_mm=.3,pitch_mm=.04,max_shift_mm=1.,ball_joints={'b':dict(region_mm=13.)})
        report={'spherical':dict(status='rejected',profile=opts['spherical'],grid=dict(lost_poses=[loss(0,9.),loss(1,9.15)]))}
        retry=Retry(None,rig(),cfg,opts)
        nxt,trace=retry.next(report)
        self.assertEqual(trace['method'],'swept_radius')
        self.assertEqual(trace['contact_mm'],9.15)
        self.assertGreater(nxt['b']['outer_mm']+.3,9.15)
        self.assertEqual(outer_contact(report['spherical'],'a'),0)
        self.assertNotEqual(profile_token(nxt),profile_token(retry.next(report)[0]))
        cfg['ball_joints']['b']['region_mm']=8.2
        alt,details=Retry(None,rig(),cfg,opts).next(report)
        self.assertLessEqual(alt['b']['outer_mm'],8.2)
        self.assertNotEqual(details['method'],'swept_radius')
        self.assertEqual(profile_token({'x':proposal(8)}),profile_token({'x':proposal(8.)}))

    def test_collision_between_links_is_not_a_ball_exemption(self):
        # Swing a vane through an offset obstacle, with no overlapping solids at rest.
        data=dict(parts=['body','arm'],cuts=[link('arm','body','swivel')])
        box=lambda x,y:tm.creation.box(extents=[.7,.7,1.]).apply_translation([x,y,0])
        s=Screen({'body':box(0,2),'arm':box(2,0)},data)
        s.neutral()
        T=matrices(data,{'arm':np.array([[0.,0,15.],[0.,0,90.]])})
        a,marks,_=s.evaluate(T)
        b,_,_=s.evaluate(T,exact=True)
        self.assertEqual(a.tolist(),[False,True])
        self.assertTrue(np.array_equal(a,b))
        self.assertGreater(marks[1][0]['overlap_mm3'],.48)


class PoseSuite(Local):
    def test_angles_repeatable_independent_and_bounded(self):
        cfg=dict(ball_joints={'a':{},'b':{}},tilt_deg=[13,17])
        a=rig()
        q,groups=challenge(a,cfg)
        other,_=challenge(a,dict(cfg,seed=7))
        self.assertTrue(all(np.array_equal(q[n],other[n])for n in q))
        self.assertFalse(np.any(q['c'][:,:2]))
        self.assertFalse(np.any(q['a'][groups['c']]))
        self.assertEqual(len(q['a']),2560)
        self.assertLessEqual(np.max(q['a'][:,1]),17)
        self.assertTrue(np.all(np.abs(q['b'][:,2])<=90))
        self.assertGreater(np.count_nonzero(q['a'][groups['combined']]),3000)
        new,_=challenge(dict(a,source_sha256='e'*64),cfg)
        self.assertFalse(np.array_equal(q['a'],new['a']))
        with self.assertRaises(ValueError):challenge(a,dict(cfg,ball_joints={'b':{}}))

    def test_equal_counts_do_not_replace_true_retention(self):
        s=Suite('grid',self.d/'t.npz',{'b':np.zeros((3,3))},{'one':slice(0,3)},
                np.array([False,False,True]))
        with self.assertRaises(ValueError):s.record(np.array([True,False,False]))
        h=s.record(np.zeros(3,bool))
        old=dict(samples=3,passed=2)
        v=retained(s.angles,s.groups,s.baseline,s.winner,{})
        v.update(passed=3,gained=1)
        s.restore(old,v,h)
        for k,value in [('passed',2),('lost',1),('gained',0),('retained',3)]:
            with self.assertRaises(ValueError):s.restore(old,{**v,k:value},h)
        for mask,angles in [(np.zeros(2,bool),s.angles['b']),
                          (np.ones(3,np.int8),s.angles['b']),
                          (np.zeros(3,bool),s.angles['b']+1),
                          (np.array([True,False,False]),s.angles['b'])]:
            np.savez(s.path,baseline_blocked=s.baseline,chosen_blocked=mask,b=angles)
            with self.assertRaises(ValueError):s.restore(old,v,digest(s.path))

    def test_recovery_calls_exact_checks_and_rejects_remaining_hits(self):
        class Bad:
            data=rig()
            def evaluate(engine,T,exact=False):
                self.assertTrue(exact)
                return np.array([True]),{},dict(boolean_checks=1)
        q={n:np.array([[0,3.,17.]])for n in ('a','b','c')}
        s=Suite('challenge',None,q,{},np.array([False]))
        with self.assertRaisesRegex(ValueError,'failed exact'):
            verify_recovered(Bad(),[s],{'bad':{'challenge':dict(lost_poses=[loss()])}},'good')
        s.baseline[:]=True
        with self.assertRaisesRegex(ValueError,'valid baseline'):
            verify_recovered(Bad(),[s],{'bad':{'challenge':dict(lost_poses=[loss()])}},'good')

    def test_camera_uses_reference_for_both_columns(self):
        a=rig()
        v={'regions':{'b':dict(center_mm=[7.,0.,0.],radius_mm=10.,
                      views={'0':dict(retreated=10),'30':dict(retreated=15)})}}
        x=np.eye(4)
        ref=dict(visible=v,pose={'transforms':{'a':x.tolist()}})
        x[0,3]=2
        got=cameras(a,ref,dict(pose={'transforms':{'a':x.tolist()}}))
        self.assertEqual(got['b']['yaw_deg'],30.)
        self.assertEqual(got['b']['pose'],[8.,0.,0.])
        scene={'a':tm.creation.box()}
        original=scene['a'].vertices.copy()
        q=posed(scene,dict(transforms={'a':x.tolist()}))
        self.assertAlmostEqual(float(q[:,:,0].max()),2.5)
        self.assertTrue(np.array_equal(scene['a'].vertices,original))


class Deck(unittest.TestCase):
    def test_sole_cavity_is_not_a_floating_part(self):
        box=md.Manifold.cube((5,5,5))
        pocket=md.Manifold.cube((1,1,.25)).translate((1,1,2))
        fixed,notes=resolve_deck_voids(box-pocket,2.,.5)
        self.assertAlmostEqual(fixed.volume(),125)
        self.assertEqual(fixed.num_tri(),box.num_tri())
        self.assertEqual(len(notes['cavities']),1)
        self.assertAlmostEqual(notes['filled_mm3'],.25)
        self.assertAlmostEqual((fixed-box).volume(),0)
        self.assertEqual(resolve_deck_voids(box,2.,.5)[1]['filled_mm3'],0)
        with self.assertRaises(ValueError):resolve_deck_voids(box-pocket,1.,.5)
        with self.assertRaises(ValueError):resolve_deck_voids(box-pocket,2.,.1)
        with self.assertRaises(ValueError):resolve_deck_voids(box+pocket.translate((9,0,0)),2.,.5)


class Clearance(unittest.TestCase):
    def test_relative_rotation_agrees_with_whole_chain(self):
        a=rig()
        q,groups=challenge(a,dict(ball_joints={'a':{},'b':{}},tilt_deg=[5,18]))
        poses=matrices(a,q)
        np.testing.assert_allclose((np.linalg.inv(poses['a'])@poses['b'])[:,:3,:3],
                                  rotations(q['b']),rtol=0,atol=1e-11)

    def test_uses_direct_counterexamples_only_once(self):
        row=loss(4,9.)
        row['angles']={'a':[1,2,3],'b':[4,8,9]}
        trial={'status':'rejected','grid':dict(lost_poses=[row])}
        refs=witnesses({'first':trial,'second':trial},rig())
        self.assertEqual(refs,{'b':[dict(sample=4,suite='grid',angles=[4,8,9])]})
        row['intersections'][0]['pair']=['body','b']
        self.assertEqual(witnesses({'first':trial},rig()),{})

    def test_exterior_excludes_bearing_and_resolves_close_patches(self):
        cut=link('arm','body','ball')
        cut['joints'][0].update(socket_diameter_mm=6.36,min_wall_mm=1.2,seam=dict(outer_mm=8.))
        data={'cuts':[cut]}
        cfg=dict(external_gap_mm=.3,ball_joints={'arm':dict(region_mm=14.)})
        refs={'arm':[dict(sample=7,suite='challenge',angles=[0.,0.,0.])]}
        fixed=tm.creation.box(extents=[1.,1.,1.]).apply_translation([8.,0.,0.])
        for gap in (.01,.22,.5):
            arm=fixed.copy().apply_translation([0.,0.,1.+gap])
            record=measure({'body':fixed,'arm':arm},data,cfg,refs)
            self.assertAlmostEqual(record['links']['arm']['minimum_mm'],min(gap,.30),places=5)
            self.assertEqual(record['tight'],['arm'] if gap<.15 else [])

    def test_local_window_follows_rotation(self):
        p=np.array([[1.,1.,1.]])
        q=np.array([[4.,4.,4.]])
        check=_nearby(p,q,.2)
        points=np.array([[1.,1.,1.],[0.,0.,np.linalg.norm(q)]])
        self.assertEqual(check(points).tolist(),p.tolist())

    def test_swept_tool_stays_local(self):
        p=np.c_[np.linspace(0,1.,15),np.zeros((15,2))]
        tool=_cutter(p,.3)
        self.assertGreater(tool.volume(),0.)
        self.assertEqual(len(tool.decompose()),1)
        self.assertTrue(np.all(np.abs(np.array(tool.bounding_box())-[0,0,0,1,0,0])<.26))


if __name__=='__main__':unittest.main()
