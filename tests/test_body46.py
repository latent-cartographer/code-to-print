"""Independent geometry-only routing controls with a neutral file name."""
from pathlib import Path
import sys
import tempfile
import unittest

import manifold3d as md
import trimesh as tm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from morphology import experiments
from route44 import plan
from slice_check import digest, read, save


def four_feet(head=True, paw=(8,11)):
    body = md.Manifold.sphere(1,32).scale((28,50,22)).translate((0,0,46))
    for x in (-14,14):
        for y in (-27,27):
            body += md.Manifold.cube((*paw,46),center=True).translate((x,y,23))
    if head:
        body += md.Manifold.cube((13,14,40),center=True).translate((0,30,67))
        body += md.Manifold.sphere(1,32).scale((17,18,17)).translate((0,30,91))
    return body


def as_mesh(solid):
    raw = solid.to_mesh64()
    return tm.Trimesh(raw.vert_properties[:,:3], raw.tri_verts, process=False)


class BodyRouting(unittest.TestCase):
    def classify(self, solid, observed=None):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            work = root/'master'
            work.mkdir()
            figure = work/'model_figure.stl'
            mesh = as_mesh(solid)
            self.assertTrue(mesh.is_volume and mesh.body_count == 1)
            mesh.export(figure)
            save(work/'effective_spec.json',dict(printer=dict(build_volume_mm=[256]*3)))
            save(work/'preferences.json',{})
            save(work/'dfm_report.json',dict(
                effective_spec_sha256=digest(work/'effective_spec.json'),
                preferences_sha256=digest(work/'preferences.json'),
                artifacts={figure.name:dict(sha256=digest(figure))},figure_sha256=digest(figure)))
            task = dict(stages={},seam_mode='auto')
            route = plan(root,task,observed,auto=True)
            proof = read(root/'routing.json')
            self.assertEqual(proof['figure_sha256'],digest(figure))
            self.assertEqual(proof['decision'],route)
            self.assertEqual(task['requested'],['auto'])
            return route,task,proof['survey']

    def test_paired_paws_neck_only_at_multiple_scales(self):
        for scale,paw in [(.77,(8,11)), (1.,(5,6)), (1.5,(8,11))]:
            with self.subTest(scale=scale,paw=paw):
                route,task,survey = self.classify(four_feet(paw=paw).scale((scale,)*3))
                self.assertEqual(survey['foot_count'],4)
                self.assertEqual(task['stance'],'quadruped')
                self.assertEqual(task['seam_mode'],'axial')
                self.assertEqual(route['regions'],['neck'])
                self.assertEqual(experiments(route)['Pivot']['preferences']['required'],{'head':'swivel'})
                self.assertTrue(task['stages']['adaptive'])

    def test_four_pads_without_neck_stock_get_no_joint(self):
        route,task,survey = self.classify(four_feet(False))
        self.assertEqual(survey['foot_count'],4)
        self.assertEqual(route['family'],'quadruped')
        self.assertEqual(route['goals'],['appearance'])
        self.assertFalse(task['stages']['fixed'] or task['stages']['adaptive'])
        self.assertIsNone(experiments(route))

    def test_three_legs_do_not_become_a_humanoid_or_quadruped(self):
        solid = md.Manifold.cube((60,64,20),center=True).translate((0,0,49))
        for x,y in [(-18,-18),(18,-18),(0,20)]:
            solid += md.Manifold.cube((10,8,44),center=True).translate((x,y,22))
        route,task,survey = self.classify(solid)
        self.assertEqual(survey['family'],'unclassified')
        self.assertTrue(route['review'])
        self.assertEqual(task['goals'],['appearance'])
        self.assertEqual(task['seam_mode'],'none')

    def test_contradictory_observation_blocks_motion(self):
        route,task,survey = self.classify(four_feet(),{'form':'upright'})
        self.assertEqual(survey['family'],'quadruped')
        self.assertTrue(route['review'])
        self.assertEqual(task['goals'],['appearance'])
        self.assertIsNone(experiments(route))


if __name__ == '__main__':
    unittest.main()
