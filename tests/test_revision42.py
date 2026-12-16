"""Executable failure cases for the 4.2 seam, reprint, posture and movie contracts."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import trimesh as tm

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from a1_project import inspect_native, write_project, load_plate
from camera_plan import CUTS, timeline, verify_timeline
from path_evidence import excavate, layers, arrays
from posture import DEFAULT, empty_rows, evaluate_one, csv_text, evaluate_csv
from revision_core import read, save, digest, validate_spec
from revision_motion import matrices, pose_grid, required_path, retained
from revision_print import compare_reprint
from revision_study import lineage
from revision_video import binding
from visible_surface import compare, EMPTY, view


def rig():
    def cut(parent,name,t,z):
        return dict(parent=parent,child=name,origin_mm=[z,0,0],normal=[0,0,1],x_axis=[1,0,0],
                    joints=[dict(type=t,center_mm=[z,0,0],diameter_mm=5)])
    return dict(source_sha256='test',parts={p:dict(model_to_stl=np.eye(4).tolist())
                    for p in ['body','arm','hand']},
                cuts=[cut('body','arm','ball',3),cut('arm','hand','swivel',6)])


class OutputCase(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path=Path(d.name)


class SeamCase(OutputCase):
    def test_invalid_input_or_hidden_feature(self):
        base=read(ROOT/'templates/revision_example.json')
        validate_spec(base)
        for k,v in [('views_deg',[30]),('pitch_mm',0.),('max_shift_mm',1.3),('seed',-1),
                    ('cover_ring',True),('camera_center_xy_mm',[0]),('prior_project_sha256','x'),
                    ('layer_overrides',{'head':.8})]:
            with self.subTest(k=k),self.assertRaises(ValueError):validate_spec({**base,k:v})

    def test_distinguish_holes_recession_new_outline_and_protrusion(self):
        before=np.zeros((3,3))
        before[0,1]=EMPTY
        after=before.copy()
        after[0,1]=4
        after[1,:]=[-1.,EMPTY,1.]
        stats,_=compare(before,after,4,1,.5)
        self.assertEqual([stats[k] for k in ('rays','retreated','holes','forward','new_outline')],[8,2,1,1,1])

    def test_internal_void_does_not_change_first_visible_surface(self):
        outer=tm.creation.box([3,3,3]).triangles
        inner=tm.creation.icosphere(radius=.7).triangles[:,::-1]
        for yaw in (-30,0,30):
            a=view(outer,np.zeros(3),4,.05,yaw)
            b=view(np.concatenate([inner,outer]),np.zeros(3),4,.05,yaw)
            self.assertTrue(np.array_equal(a,b))
            self.assertGreater(compare(a,b,4,.05,.5)[0]['rays'],1000)

    def test_lost_old_pose_with_larger_total_is_rejected(self):
        before=np.array([False,False,True,True])
        after=np.array([True,False,False,False])
        out=retained({'a':np.arange(12).reshape(4,3)},dict(all=slice(4)),before,after,{0:['body/arm']})
        self.assertEqual((out['retained'],out['lost']),(1,1))
        self.assertEqual(out['lost_poses'][0]['angles']['a'],[0,1,2])
        self.assertEqual(out['lost_poses'][0]['intersections'],['body/arm'])

    def test_downstream_hand_follows_shifted_shoulder(self):
        a=rig()
        pose=required_path(a,{'arm':{'Z':90}},1)
        moved=matrices(a,pose,euler=True)
        self.assertEqual(len(moved['arm']),91)
        self.assertTrue(np.allclose(moved['hand'][-1]@[6,0,0,1],[3,3,0,1]))
        a['cuts'][0]['joints'][0]['center_mm'][0]+=1.
        changed=matrices(a,pose,euler=True)
        self.assertTrue(np.allclose(changed['hand'][-1]@[6,0,0,1],[4,2,0,1]))
        with self.assertRaises(ValueError):required_path(a,{'arm':{'Z':91}},1)

    def test_cross_joint_grid_includes_child_and_is_repeatable(self):
        a=rig()
        c=dict(ball_joints={'arm':{}},tilt_deg=[5,10],twist_step_deg=45,bearing_step_deg=45,
               random_poses=20,seed=1)
        p,g=pose_grid(a,c)
        self.assertTrue(np.array_equal(p['hand'],pose_grid(a,c)[0]['hand']))
        self.assertTrue((p['hand'][g['combined'],2]!=0.).any())
        self.assertTrue((p['hand'][g['arm']]==0.).all())

    def test_cannot_reuse_changed_wrist_even_if_hand_hash_matches(self):
        src=self.path/'stock'
        dst=self.path/'new'
        src.mkdir()
        dst.mkdir()
        a=rig()
        b=deepcopy(a)
        for n in a['parts']:
            (src/(n+'.stl')).write_bytes(n.encode())
            (dst/(n+'.stl')).write_bytes((n if n=='hand' else n+'x').encode())
        paths={'hand':dict(samples=10)}
        self.assertEqual(lineage(a,b,src,dst,paths)['reuse'],['hand'])
        with self.assertRaisesRegex(ValueError,'travel'):lineage(a,b,src,dst,{})
        b['cuts'][1]['joints'][0]['diameter_mm']=5.01
        with self.assertRaisesRegex(ValueError,'interface'):lineage(a,b,src,dst,paths)

    def test_video_rejects_stale_pivot_and_old_part(self):
        d=self.path
        (d/'parts').mkdir()
        a=rig()
        hashes={}
        for n,p in a['parts'].items():
            file=d/'parts'/(n+'.stl')
            file.write_text(n)
            hashes[n]=p['sha256']=digest(file)
        save(d/'changes.json',{'after':hashes})
        angles={'arm':{'Z':31}}
        pose=matrices(a,required_path(a,angles,1),euler=True)
        save(d/'pose.json',dict(angles_deg=angles,transforms={n:t[-1].tolist()for n,t in pose.items()}))
        save(d/'plates.json',{})
        save(d/'parts/assembly.json',a)
        self.assertEqual(binding(d)['parts'],hashes)
        a['cuts'][0]['joints'][0]['center_mm'][0]=4.
        save(d/'parts/assembly.json',a)
        with self.assertRaisesRegex(ValueError,'pivot'):binding(d)
        (d/'parts/arm.stl').write_bytes(b'old')
        with self.assertRaisesRegex(ValueError,'stale STL'):binding(d)


class PlateCase(OutputCase):
    def setUp(self):
        super().setUp()
        self.s=dict(printer_settings_id='Bambu Lab A1 0.4 nozzle',layer_height='0.12')
        self.m={n:tm.creation.box([8,9,10]).apply_translation([0,0,5])for n in ['head','torso']}
        self.bed=[256,256,256]
        self.file=self.path/'first.3mf'
        self.p=write_project(self.file,self.m,self.s,'BambuStudio-02.09.02.65',{'head':.08},self.bed)

    def test_round_trip_and_bed_bounds(self):
        self.assertEqual(set(self.p['parts']),{'head','torso'})
        self.assertEqual(self.p['parts']['head']['layer_mm'],.08)
        self.assertEqual(self.p['parts']['torso']['layer_mm'],.12)
        with self.assertRaisesRegex(ValueError,'override'):
            inspect_native(self.file,self.m,self.s,{},self.bed)
        with self.assertRaisesRegex(ValueError,'crowded'):
            write_project(self.path/'bad.3mf',self.m,self.s,'BambuStudio-02.09.02.65',{},self.bed,
                          {n:[90,90] for n in self.m})

    def test_reprint_ignores_only_layout(self):
        for i,ov in enumerate([{'head':.08},{}]):
            f=self.path/f'new{i}.3mf'
            write_project(f,self.m,self.s,'BambuStudio-02.09.02.65',ov,self.bed,{'head':[42,64],'torso':[90,64]})
            self.assertEqual(compare_reprint(self.file,f)['compatible'],not i)
        mod={**self.m,'head':tm.creation.box([8.01,9,10]).apply_translation([0,0,5])}
        f=self.path/'actual.3mf'
        write_project(f,mod,self.s,'BambuStudio-02.09.02.65',{'head':.08},self.bed)
        self.assertFalse(compare_reprint(self.file,f)['compatible'])

    def test_native_steps_come_from_paths(self):
        f=np.array([[5,6,9,10,z,.2,.4,0] for z in [.20,.28,.36]])
        labels=np.full(3,4)
        plate=dict(parts={'head':dict(layer_mm=.08,bounds_mm=[[5,6,0],[9,10,.36]])})
        self.assertEqual(layers(f,labels,plate,{'head':4})['head']['subsequent_intervals'],2)
        f[1,4]=.32
        with self.assertRaisesRegex(ValueError,'heights'):layers(f,labels,plate,{'head':4})

    def test_arcs_exclude_wipes_and_travel(self):
        src=self.path/'toolpath'
        src.write_text("M83\n; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n; LAYER_HEIGHT: 0.2\n; LINE_WIDTH: 0.4\n; OBJECT_ID: 7\n; FEATURE: Outer wall\nG1 X0 Y0 Z0.2\nG3 X1 Y1 I0 J1 E0.4\n; WIPE_START\nG1 X3 Y3 E1\n; WIPE_END\nG1 X40 Y40\n")
        result=excavate(src,self.path)
        p,ids=arrays(self.path)
        self.assertEqual(result['counts']['arcs'],1)
        self.assertGreater(len(p),1)
        self.assertTrue(np.all(ids==7))
        self.assertTrue(np.allclose(p[-1,2:4],[1.,1.]))


class PostureCase(unittest.TestCase):
    def setUp(self):
        self.ctx=dict(fingerprint='joint01',target=1.25,protocol=DEFAULT)
        self.set={('test','arm'):self.ctx}
        self.blank=next(empty_rows(self.set))
        self.row=dict(self.blank,material_lot='PLA1',sample_id='piece1',tested_at='2025-04-01T14:00:00+08:00',
            postprocess='仅清支撑',latches='是',rotates='yes',free_of_external_stop='yes',
            measured_nmm='1.4',supported_deg='90',released_deg='89',delay_s='60',delayed_deg='88',
            cycles='30',after_cycles_supported_deg='90',after_cycles_released_deg='89',
            after_cycles_delay_s='61',after_cycles_delayed_deg='87',long_hours='8',long_deg='86')

    def check(self,**kw):
        return evaluate_one({**self.row,**kw},self.ctx)

    def test_click_and_immediate_drop(self):
        out=self.check(released_deg='2',long_deg='',measured_nmm='0')
        self.assertEqual(out['status'],'fail')
        self.assertEqual(out['results']['latch'],'pass')
        self.assertEqual(out['results']['release'],'fail')
        self.assertEqual(out['results']['torque'],'fail')
        self.assertEqual(out['results']['long'],'pending')

    def test_no_drift_credit_for_unfinished_or_modified_specimens(self):
        self.assertEqual(self.check()['status'],'pass')
        for k,v in [('postprocess','热熔胶'),('free_of_external_stop','否'),('cycles','29'),
                    ('delay_s','59'),('after_cycles_delay_s','59'),('long_hours','7'),('tested_at','')]:
            with self.subTest(k=k):
                self.assertEqual(self.check(**{k:v})['status'],'pending')
        self.assertEqual(self.check(long_deg='70')['results']['long'],'fail')
        self.assertEqual(self.check(after_cycles_released_deg='80')['results']['wear'],'fail')

    def test_identity_and_measurement_validation(self):
        for k,v in [('fingerprint','old'),('target_nmm','1.2'),('delayed_deg','nan'),
                    ('tested_at','2025-01-01'),('cycles','1.5'),('rotates','?')]:
            with self.subTest(k=k),self.assertRaises(ValueError):self.check(**{k:v})
        s=csv_text(self.set)
        result=evaluate_csv(self.set,s)
        self.assertFalse(result['production_ready'])
        self.assertTrue(all(x=='pending'for x in result['observations'][0]['results'].values()))
        with self.assertRaisesRegex(ValueError,'duplicate'):evaluate_csv(self.set,s+s.splitlines(True)[1])


class CameraCase(unittest.TestCase):
    def setUp(self):
        self.p=np.array([[x,0,x+1,0,.2*(z+1),.2,.4,0]for z in range(100) for x in range(40)])
        self.ids=np.ones(len(self.p),int)
        self.t=timeline(self.p,self.ids)

    def test_show_head_only_when_one_object_tracks_nozzle(self):
        checks=verify_timeline(self.t,self.p,self.ids)
        self.assertEqual([s['mode'] for s in checks].count('local_nozzle'),4)
        self.assertEqual([s['mode'] for s in checks].count('no_head_no_rail_no_cables'),2)
        self.t[CUTS[2],1]=50.
        with self.assertRaisesRegex(ValueError,'hidden'):verify_timeline(self.t,self.p,self.ids)

    def test_wrong_plate_or_nozzle(self):
        old=self.p.copy()
        old[:,2]+=1.
        with self.assertRaisesRegex(ValueError,'nozzle'):verify_timeline(self.t,old,self.ids)
        self.ids[int(self.t[6,4])-1]=2
        with self.assertRaisesRegex(ValueError,'multiple'):verify_timeline(self.t,self.p,self.ids)

    def test_frame_order(self):
        self.t[90,0]=91
        with self.assertRaisesRegex(ValueError,'incomplete'):verify_timeline(self.t,self.p,self.ids)


if __name__=='__main__':
    unittest.main()
