"""Cross-stage checks of the V4.5 entry, dispatch, profile, slice and package contracts."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from compare_kits import merge_prefs,plate_record
from workflow import doctor,task_list,archive
from slice_check import expand,toolpaths,save,digest,read
from release_report import validate_index
from kit_manifest import build,verify
import trimesh as tm


class FlowTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir=Path(tmp.name)

    def test_version_resolved_through_skill_directory_link(self):
        dst=self.dir/'linked-v41'
        dst.symlink_to(ROOT,target_is_directory=True)
        out=subprocess.check_output([dst/'ctp','doctor'],cwd=self.dir,text=True)
        data=json.loads(out)
        self.assertEqual(data['version'],'4.5.0')
        self.assertEqual(data['root'],str(ROOT))
        self.assertEqual(data['code_sha256'],doctor()['code_sha256'])

    def test_goals_independent(self):
        p=ROOT/'pyproject.toml'
        self.assertFalse(task_list(p,['fixed'])['stages']['showcase'])
        self.assertFalse(task_list(p,['video'])['stages']['adaptive'])
        self.assertTrue(task_list(p,['motion'])['stages']['uncut'])
        with self.assertRaisesRegex(ValueError,'invalid goals'): task_list(p,['stray'])

    def test_route_conflict_and_custom_density(self):
        prefs=dict(material='PLA',density_g_cm3=1.29,nozzle_mm=.2,process=dict(layer_height_mm=.06),
                   allow_hardware=False,required={'neck':'moving'},min_hold_ratio=1.3)
        self.assertEqual(merge_prefs(prefs,{'required':{'hand':'fixed'}})['required']['neck'],'moving')
        for key,value in [('density_g_cm3',1.24),('nozzle_mm',.4),('material','PETG'),
                          ('allow_hardware',True),('required',{'neck':'fixed'}),
                          ('min_hold_ratio',1.2),('process',{'layer_height_mm':.12})]:
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,key if key!='process' else 'layer_height'):
                merge_prefs(prefs,{key:value})

    def test_includes_and_circular_preset(self):
        save(self.dir/'base.json',dict(a=1,b=2))
        save(self.dir/'extra.json',dict(c=4))
        save(self.dir/'actual.json',dict(inherits='base',include=['extra'],b=3))
        self.assertEqual(expand(self.dir,'actual'),dict(a=1,b=3,c=4))
        save(self.dir/'extra.json',dict(inherits='actual'))
        with self.assertRaisesRegex(ValueError,'circular'):expand(self.dir,'actual')

    def test_extrusion_estimate_ignores_startup_and_retractions(self):
        g=(b'G1 X1 Y1 E900\n; CHANGE_LAYER\n; OBJECT_ID: 3\n; FEATURE: Outer wall\nG1 X1 Y3\n'
           b'G1 X4 Y5 E1.00\n; FEATURE: Support interface\nG2 X4 Y4 I0 J1 E10\n'
           b'G1 X6 E-9\nG1 E99\n; CHANGE_LAYER\n; FEATURE: Support\nG1 Y3 E10\n')
        s=dict(filament_density=1.24,filament_diameter=1.75)
        out=self.dir/'first_layer.png'
        row=toolpaths(g,s,out)
        self.assertTrue(out.is_file())
        self.assertEqual(row['support_g_est'],.060)
        self.assertEqual(row['first_layer_extrusion_mm_by_id'],{'3':1.0})
        self.assertEqual(row['layer_events'],2)
        with self.assertRaisesRegex(ValueError,'Absolute'):toolpaths(g+b'M82\n',s,out)
        with self.assertRaisesRegex(ValueError,'No labeled'):toolpaths(b'',s,out)

    def test_stale_plate_or_density_blocked(self):
        p=self.dir/'plate.3mf'
        p.write_bytes(b'example')
        prefs=dict(process=dict(profile_sha256='abc',layer_height_mm=.06),density_g_cm3=1.29,nozzle_mm=.2)
        r=dict(status='sliced',outside=False,source=p.name,source_sha256=digest(p),preset_sha256='abc',
               settings=dict(nozzle_diameter='0.2',filament_density='1.29',layer_height='0.06'))
        save(self.dir/'slice.json',r)
        (self.dir/'first_layer.png').touch()
        self.assertEqual(plate_record(p,self.dir,prefs)['status'],'sliced')
        with self.assertRaisesRegex(ValueError,'process changed'):plate_record(p,self.dir,dict(prefs,density_g_cm3=1.24))
        p.write_bytes(b'new')
        with self.assertRaisesRegex(ValueError,'stale slice'):plate_record(p,self.dir,prefs)

    def test_links_and_zip(self):
        root=self.dir/'kit'
        root.mkdir()
        (root/'index.html').write_text('<a href="plate.3mf">plate</a>')
        with self.assertRaisesRegex(ValueError,'broken link'):validate_index(root)
        (root/'plate.3mf').write_bytes(b'x')
        validate_index(root)
        build(root)
        path=self.dir/'kit.zip'
        self.assertEqual(archive(root,path),digest(path))
        with zipfile.ZipFile(path) as z:self.assertEqual(len(z.namelist()),3)
        with self.assertRaises(ValueError):archive(root,path)
        (root/'plate.3mf').write_bytes(b'changed')
        with self.assertRaises(ValueError):verify(root)

    def test_full_offline_route_without_slicer_or_video(self):
        src=self.dir/'test.stl'
        tm.creation.box(extents=[8,12,25]).export(src)
        config=self.dir/'spec.json'
        save(config,dict(display_base=dict(style='none'),geometry=dict(target_height_mm=50)))
        dest=self.dir/'结果'
        result=subprocess.run([ROOT/'ctp','run',src,'--spec',config,'--goals','appearance','--out-dir',dest],
                              cwd=self.dir,text=True,capture_output=True,timeout=120)
        self.assertEqual(result.returncode,0,result.stderr[-900:])
        self.assertEqual(read(dest/'release.json')['slicing'],'pending')
        self.assertFalse(read(dest/'release.json')['production_ready'])
        self.assertEqual(read(dest/'release.json')['geometry'],'review_foot_contact')
        self.assertFalse((dest/'video').exists())
        self.assertFalse((dest/'master/video_base.glb').exists())
        self.assertTrue((dest/'kits/U/plate_01.3mf').exists())
        verify(dest)
        validate_index(dest)
