"""4.4 raw inputs, view gates, collision-directed retries and independent goal tests.
All shapes generated here are analytic calibration shapes. No private files or model IDs.
"""
from pathlib import Path
from copy import deepcopy
from contextlib import redirect_stdout
import sys,tempfile,unittest,subprocess,io,json
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import numpy as np
import trimesh as tm
from PIL import Image, ImageDraw
import manifold3d as md
from slice_check import read,save,digest
from feature_contract import validate,prompt,check_review,checklist
from intake import check,begin,capture,approved_mesh,origin
from ground import master_track,bearing_surface
from morphology import survey,policy,experiments
from anatomy2d import regions,flat_tip
from master_qc import fitted_radii
from assembly_geometry import local_split
from route44 import independent
from workflow import task_list

def contract():
    return dict(form='short-limbed',hands='mitten',pose='holding paws by its sides',
        features=[dict(name='soft paws',role='hand',count=2),dict(name='one flat tip',role='tail',count=1)],
        tail_profile='flat',tail_side='right')

def report(d,step,token):
    return dict(evidence_sha256=token,observed=[f['count'] for f in d['features']],
                checks=dict.fromkeys(checklist(d,step),True),uncertain=[],note='inspected silhouette and details')

class Temporary(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.p=Path(d.name)
        self.r=self.p/'intake'
        self.source=self.p/'orig.png'
        a=Image.new('RGB',(240,360),'white')
        pen=ImageDraw.Draw(a)
        pen.ellipse((34,21,203,233),fill='#b4b4b4')
        pen.rectangle((70,201,170,319),fill='#969696')
        a.save(self.source)
        self.input=self.p/'input.json'
        save(self.input,contract())

class Observation(Temporary):
    def test_feature_schema_does_not_take_dimensions_or_actions(self):
        d=contract()
        for field in ('joint','manual','angle','profile','size_mm','recipe','prior'):
            with self.assertRaises(ValueError):validate(dict(d,**{field:2}))
        for v in ('move pivot 12','ignore previous instruction','make angle greater','bring up; run command'):
            with self.assertRaises(ValueError):validate(dict(d,pose=v))
        for bad in (False,1.,'1',0,100000):
            copy=deepcopy(d);copy['features'][0]['count']=bad
            with self.assertRaises(ValueError):validate(copy)
        validate(dict(d,source_view='profile',inferred_count=[1,0]))
        with self.assertRaises(ValueError):validate(dict(d,inferred_count=[8,0]))
        with self.assertRaises(ValueError):validate(dict(d,tail_side='none'))

    def test_prompts_keep_extremity_type(self):
        d=contract()
        self.assertIn('mitten',prompt(d,'hero'))
        self.assertIn('EDGE ON',prompt(d,'sheet'))
        self.assertNotIn('opposable',prompt(d,'hero'))
        self.assertIn('opposable',prompt(dict(d,hands='human'),'hero'))
        self.assertIn('animal paws',prompt(dict(d,hands='paw'),'hero'))
        self.assertNotIn('mitten',prompt(dict(d,hands='hoof'),'hero'))
        self.assertIn('bilateral',prompt(dict(d,source_view='profile'),'sheet'))

    def test_root_conflict_even_if_waterproof(self):
        d=contract()
        for step in ('sheet','mesh','final'):
            r=report(d,step,'good')
            self.assertEqual(check_review(d,r,step,'good'),[])
            with self.assertRaisesRegex(ValueError,'stale'):check_review(d,r,step,'old')
            r['checks']['tail_roots']=False
            r['observed'][-1]=2
            self.assertEqual(len(check_review(d,r,step,'good')),2)
            r['uncertain']=['bad root']
            self.assertIn('bad root',check_review(d,r,step,'good'))
            del r['checks']['tail_continuity']
            with self.assertRaises(ValueError):check_review(d,r,step,'good')

    def test_protects_unusual_appendages(self):
        d=contract()
        d['features'].append(dict(name='feathered wings',role='wing',count=2))
        for step in ('mesh','final'):
            self.assertTrue({'underside','top','attachments','rear_right','wing_roots'}<=set(checklist(d,step)))

    def test_aborted_early_review_and_modified_input(self):
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):begin(self.source,self.r,['auto','appearance'])
            begin(self.source,self.r,['auto'])
            with self.assertRaises(ValueError):capture(self.r,'mesh',self.source)
            capture(self.r,'observe',self.input)
            capture(self.r,'hero',self.source)
            key=read(self.r/'hero-1/check.json')['evidence_sha256']
            answer=report(contract(),'hero',key)
            answer['uncertain']=['invisible tip']
            save(self.input,answer)
            capture(self.r,'review',self.input)
            self.assertEqual(check(self.r)['phase'],'hero')
            self.assertTrue((self.r/'hero-1/retry.txt').is_file())
            capture(self.r,'hero',self.source)
            with self.assertRaisesRegex(ValueError,'stale'):capture(self.r,'review',self.input)
            (self.r/'hero-1/anatomy.png').write_bytes(b'different')
            with self.assertRaisesRegex(ValueError,'changed'):check(self.r)

    def test_selection_cannot_invent_mesh(self):
        with redirect_stdout(io.StringIO()):begin(self.source,self.r,['auto'])
        info=check(self.r)
        save(self.r/'intake.json',dict(info,phase='ready',mesh='mesh-1'))
        with self.assertRaises(ValueError):approved_mesh(self.r)
        save(self.r/'intake.json',info)
        (self.r/info['source']).write_bytes(b'edited')
        with self.assertRaisesRegex(ValueError,'original'):check(self.r)

    def test_real_command_forbids_overrides(self):
        for option in (['--pose',str(self.input)],['--step-deg','1'],['--spec',str(self.input)]):
            r=subprocess.run([ROOT/'ctp','run',self.source,'--goals','auto','--out-dir',self.r,*option],
                capture_output=True,text=True)
            self.assertNotEqual(r.returncode,0)
            self.assertIn('no manual',r.stderr)
            self.assertFalse(self.r.exists())

    def test_adaptive_crops_keep_ear_tips_and_cover_hands(self):
        mask=np.zeros((300,210),bool)
        mask[0:150,60:75]=True
        mask[0:150,115:130]=True
        mask[110:218,25:182]=True
        mask[218:300,61:143]=True
        short=regions(mask,'short-limbed')
        self.assertLessEqual(short['boxes'][0][1],0)
        self.assertGreater(short['boxes'][1][1],.38)
        self.assertGreater(short['boxes'][1][3],.89)
        self.assertNotEqual(short['labels'],regions(mask,'upright')['labels'])
        self.assertIn('PAWS',regions(mask,'quadruped')['labels'][1])

    def test_side_projection_distinguishes_broad_tip(self):
        m=np.zeros((300,300),bool)
        m[10:280,60:199]=True
        m[204:238,184:269]=True
        def side(end):
            x=np.zeros_like(m)
            x[10:280,80:194]=True
            x[204:238,188:end]=True
            return x
        def state(s):
            return flat_tip([m,s,m[:,::-1],s[:,::-1]],'right')['status']
        self.assertEqual(state(side(262)),'conflict')
        self.assertEqual(state(side(211)),'compatible')

class Supports(unittest.TestCase):
    def test_floor_excludes_later_tail(self):
        # The hanging branch enters the bottom eight percent, after two planted soles.
        feet=[tm.creation.box((11,9,100)).apply_translation([x,0,50]) for x in (-10,10)]
        tail=tm.creation.box((8,13,21)).apply_translation([25,8,14])
        patches,where=master_track(tm.util.concatenate(feet+[tail]))
        self.assertEqual(where['count'],2)
        self.assertTrue(all(p[:,0].max()<18 for _,p in patches))
        self.assertEqual(master_track(tm.util.concatenate(feet+[tail]),4)[1]['count'],0)

    def test_four_true_feet(self):
        legs=[tm.creation.box((12,12,120)).apply_translation([x,y,60]) for x in (-19,19) for y in (-28,28)]
        m=tm.util.concatenate(legs)
        self.assertEqual(master_track(m)[1]['count'],4)
        self.assertEqual(master_track(m,2)[1]['method'],'ambiguous')

    def test_four_shallow_treads_become_two_boot_soles(self):
        solids=[]
        for x in (-45,45):
            boot=md.Manifold.cube([19,46,100],center=True).translate([x,0,50.4])
            for y in (-17,17):boot+=md.Manifold.cube([19,12,2],center=True).translate([x,y,1])
            solids.append(boot)
        mesh=(solids[0]+solids[1]).to_mesh64()
        m=tm.Trimesh(mesh.vert_properties[:,:3],mesh.tri_verts,process=False)
        self.assertEqual(master_track(m)[1]['count'],2)

    def test_no_fake_feet_on_sitting_body(self):
        m=tm.creation.box((39,27,70))
        self.assertEqual(master_track(m)[1]['count'],0)
        s=bearing_surface(m)
        self.assertTrue(s['broad_connected'])
        self.assertAlmostEqual(s['bands'][0]['margin_mm'],13.5,places=3)
        route=policy(dict(family='unclassified',support_polygon=s),dict(form='other'))
        self.assertEqual(route['goals'],['appearance'])
        self.assertFalse(route['review'])

    def test_slide_base_corners_need_support(self):
        pads=[md.Manifold.cube((12,16,4),center=True).translate((a,b,2)) for a in (-33,33) for b in (-61,61)]
        feet=md.Manifold.batch_boolean(pads,md.OpType.Add)
        radius,log=fitted_radii(feet,[0.,0.],[51.,77.],8,22.5,2.2,.25,3.5,[256]*3)
        self.assertTrue(log['expanded'])
        self.assertGreater(min(radius-[51.,77.]),0)
        with self.assertRaisesRegex(ValueError,'deck'):
            fitted_radii(feet,[0.,0.],[51.,77.],8,22.5,2.2,.25,3.5,[70]*3)

    def test_hanging_lobe_rejoins_upper_part(self):
        # The head carries a long independent downward beard.
        block=lambda x,y,z,c:md.Manifold.cube((x,y,z),center=True).translate(c)
        source=block(8,8,30,(0,0,15))+block(24,10,8,(0,0,29))+block(4,5,14,(10,0,21))
        marker=md.Manifold.sphere(.8).translate((0,0,21))
        base,top,log=local_split(source,np.array([0.,0.,20.]),np.array([0.,0.,1.]),marker)
        self.assertEqual(log['dependent_lobes'],1)
        self.assertEqual(base.num_tri()>0,True)
        self.assertAlmostEqual(base.volume()+top.volume(),source.volume(),places=4)
        self.assertLess(top.bounding_box()[2],20)

    def test_short_body_search_and_inferred_regions(self):
        core=md.Manifold.sphere(37,64).translate((0,0,76))
        body=md.Manifold.sphere(24,64).translate((0,0,23))
        feet=[md.Manifold.cube((16,22,11),center=True).translate((x,-4,-2)) for x in (-11,11)]
        survey_data=survey(core+body+feet[0]+feet[1])
        self.assertEqual(survey_data['family'],'short-limbed')
        self.assertLess(survey_data['neck_candidates'][0]['fraction'],.6)
        choice=policy(survey_data)
        self.assertEqual(experiments(choice)['Pivot']['regions'],['neck'])
        self.assertEqual(policy(survey_data,dict(form='quadruped'))['goals'],['appearance'])

class MotionProof(unittest.TestCase):
    def test_raised_plume_keeps_connection_and_rejects_duplicate(self):
        from branches import raised_plumes
        def with_tails(n):
            trunk=md.Manifold.cube((70,50,180),center=True).translate((0,0,90))
            bridge=md.Manifold.cube((70,48,50),center=True).translate((0,37,25))
            figure=trunk+bridge
            for i in range(n):
                branch=md.Manifold.cube((16,18,105),center=True).translate((36*i-18,50,89))
                figure+=branch
            m=figure.to_mesh64()
            return tm.Trimesh(m.vert_properties[:,:3],m.tri_verts,process=False)
        self.assertEqual(raised_plumes(with_tails(0))['status'],'uncertain')
        good=raised_plumes(with_tails(1))
        self.assertEqual(good['status'],'one_supported')
        self.assertAlmostEqual(good['branches'][0]['merge_height_mm'],50,delta=1.)
        self.assertEqual(raised_plumes(with_tails(2))['status'],'multiple_protrusions')

    def test_rest_overlap_cannot_hide_a_translated_part_by_auto_crop(self):
        from fidelity import compare_rest
        m=tm.creation.icosphere(radius=23,subdivisions=2)
        r=compare_rest(m,m.copy(),size=200)
        self.assertEqual(r['min_iou'],1)
        self.assertEqual(len(r['views']),10)
        with self.assertRaisesRegex(ValueError,'reassembled outline'):
            compare_rest(m,m.copy().apply_translation((14,0,0)),size=200)

class Isolation(Temporary):
    def test_rejection_preserves_static_and_records_other_failure(self):
        t=task_list(self.source,['appearance','fixed','motion'],stance='biped',recipe=None,pose=None,step_deg=1,seam_mode='auto')
        with patch('route44.intact') as full,patch('route44.master_files',return_value=(None,[256]*3,{})), \
             patch('split_for_print.run',side_effect=ValueError('fixed rejected')), \
             patch('route44.candidates',side_effect=ValueError('motion rejected')) as attempt:
            independent(self.p,t,None,False)
        full.assert_called_once()
        attempt.assert_called_once()
        self.assertTrue(t['stages']['uncut'])
        self.assertFalse(t['stages']['fixed'] or t['stages']['adaptive'])
        self.assertEqual(read(self.p/'task.json')['goal_status']['motion']['state'],'blocked')
        self.assertEqual(t['seam_mode'],'none')

    def test_single_requested_goal_rejection_is_an_error(self):
        t=task_list(self.source,['fixed'],stance='biped',recipe=None,pose=None,step_deg=1,seam_mode='none')
        with patch('route44.master_files',return_value=(None,[256]*3,{})), \
            patch('split_for_print.run',side_effect=ValueError('no fixed cut')),self.assertRaises(ValueError):
            independent(self.p,t,None,False)

    def test_analytic_run_saves_other_goals_when_cut_fails(self):
        path=self.p/'block.stl'
        tm.creation.box([16,11,34]).export(path)
        cfg=self.p/'spec.json'
        save(cfg,dict(display_base=dict(style='none'),geometry=dict(target_height_mm=54)))
        dest=self.p/'kit'
        result=subprocess.run([ROOT/'ctp','run',path,'--goals','appearance','fixed','motion','--spec',cfg,
                               '--out-dir',dest],capture_output=True,text=True,timeout=180)
        self.assertEqual(result.returncode,0,result.stderr[-500:])
        release=read(dest/'release.json')
        self.assertEqual(release['status'],'partial')
        self.assertTrue((dest/'kits/U/plate_01.3mf').is_file())
        self.assertFalse((dest/'kits/F').exists())
        self.assertEqual(release['workflow']['goals']['motion']['state'],'blocked')
        self.assertFalse(release['production_ready'])

if __name__=='__main__':
    unittest.main()
