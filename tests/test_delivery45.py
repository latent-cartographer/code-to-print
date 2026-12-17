"""Model-independent negative controls. Substitute real solids, not only bad report flags."""
import sys,tempfile,unittest
from pathlib import Path
import numpy as np
import trimesh as tm
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tools')]
import guard45 as g
from delivery45 import grouped,layers_for,readback,ap
from reprint import compare,diff


def rig():
    return dict(parts={n:dict(model_to_stl=np.eye(4).tolist()) for n in ('post','cap')},
        cuts=[dict(parent='post',child='cap',normal=[0,0,1],x_axis=[1,0,0],origin_mm=[0,0,0],
            joints=[dict(type='ball',center_mm=[0,0,0],socket_diameter_mm=4,diameter_mm=3.6,
                           seam={'outer_mm':8})])])

def pair(gap=.48):
    return dict(cap=tm.creation.box((22,22,4)).apply_translation([0,0,2+gap]),
                post=tm.creation.box((24,24,6)).apply_translation([0,0,-3]))

class ReleaseTest(unittest.TestCase):
    def test_gap_scales_and_both_substitutions_fail(self):
        for scale in (.75,1.,1.5):
            source=pair()
            for m in source.values():m.apply_scale(scale)
            graph=rig();j=graph['cuts'][0]['joints'][0]
            j['socket_diameter_mm']*=scale
            j['seam']['outer_mm']*=scale
            gap=g.seam_guard(source,source,graph,.4)['cap']['readback']
            self.assertEqual(gap['paired_rays'],24)
            self.assertAlmostEqual(gap['radius_mm'],6*scale)
            np.testing.assert_allclose(gap['axial_mm'],.48*scale)
            for missing in ('cap','post'):
                target={**source,missing:source[missing].copy().apply_translation([0,0,1.2])}
                with self.assertRaisesRegex(ValueError,'seam'):
                    g.seam_guard(source,target,graph,.4)

    def test_substitutions_preserving_gap_fail_on_inventory_and_identity(self):
        source=pair()
        for target in ({'cap':source['cap']},dict(source,extra=source['cap']),
                       {n:m.copy().apply_translation([.01,0,0])for n,m in source.items()}):
            with self.assertRaises(ValueError):g.match_parts(source,target)

    def test_verify_even_an_empty_or_repeated_reprint_inventory(self):
        from delivery45 import verify_plates
        a={'parts':{'cap':{}}}
        both={'parts':{'cap':{},'base':{}}}
        models={'cap':object(),'base':object()}
        for plates in ({},{'plate1':a},{'plate1':a,'plate2':a},{'plate1':both,'plate2':a}):
            with self.assertRaisesRegex(ValueError,'plate inventory'):
                verify_plates(None,None,plates,models,None,None,None,None,True)

    def test_pack_splits_for_large_base(self):
        models={n:tm.creation.box([182,153,12]) for n in 'abc'}
        self.assertEqual(len(grouped(models,[256]*3)),3)
        with self.assertRaises(ValueError): grouped({'huge':tm.creation.box([400,370,4])},[256]*3)

    def test_auto_layers_follow_axes_not_names(self):
        d=rig()
        prefs={'nozzle_mm':.4,'process':{'layer_height_mm':.12}}
        self.assertEqual(layers_for(d,{},prefs),{'cap':.08})
        d['cuts'][0]['normal']=[1,0,0]
        self.assertEqual(layers_for(d,{},prefs),{})
        self.assertEqual(layers_for(d,{'seam_mode':'explicit','revision':{'layer_overrides':{'cap':.16}}},prefs),{'cap':.16})

    def test_reuse_needs_geometry_and_process(self):
        src=pair()['cap']
        row={'mesh':src,'options':{'layer_height':.12}}
        self.assertTrue(compare('x',src,row,row)['compatible'])
        self.assertFalse(compare('x',src,row,dict(row,options={}))['compatible'])
        self.assertFalse(compare('x',src.copy().apply_scale(1.1),row,row)['compatible'])

    def test_mixed_patch_keeps_the_other_half_and_rejects_an_altered_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            d=rig()
            d['parts']['foot']={}
            a=pair()
            a['foot']=tm.creation.box([8,8,6])
            b=dict(a,cap=tm.creation.box([21,21,6]))
            settings=dict(printer_settings_id='Bambu Lab A1 0.4 nozzle',layer_height='.12')
            old=root/'old.3mf'
            new=root/'new.3mf'
            key=ap.write_project(new,a,settings,'BambuStudio-02.09.00',{},[256]*3)
            ap.write_project(old,b,settings,'BambuStudio-02.09.00',{},[256]*3)
            plates={'plate_01':key}
            batch,reuse,_=diff(root,{'plates':plates},old,settings,d)
            self.assertEqual(set(batch),{'cap','post'})
            self.assertEqual(set(reuse),{'foot'})
            new.write_bytes(old.read_bytes())
            with self.assertRaisesRegex(ValueError,'changed'):readback(root,plates)

    def test_no_flex_exemption_on_unrelated_collision(self):
        m=pair(-.5)
        a=rig();a['cuts']=[]
        with self.assertRaisesRegex(ValueError,'collision'):
            g.rest_checks({n:g.to_solid(v) for n,v in m.items()},a,{})

if __name__=='__main__':unittest.main()
