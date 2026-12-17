"""The optional trial keeps the measured joint frame even on an angled source part."""
from pathlib import Path
import sys
import unittest

import numpy as np
import trimesh as tm

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE/'tools'))
sys.path.insert(0, str(BASE/'tests'))

from test_fit45 import coupon
from spring_sample import clip, _path, to_solid
from fit45 import optimize


def fixture():
    data,parts=coupon('d_peg',5.,depth=4.5)
    data['build_volume_mm']=[256,256,256]
    # Tilt only the printed key. The assembly still has coaxial mates.
    rot=tm.transformations.euler_matrix(.2,.24,-.5)
    peg=parts['hub']
    rot[2,3]=-np.min(np.einsum('ij,j->i',peg.vertices,rot[2,:3]))
    peg.apply_transform(rot)
    record=data['parts']['hub']
    record['model_to_stl']=(rot@record['model_to_stl']).tolist()
    meshes,_,fit=optimize(data,parts)
    return data,fit,meshes,dict(hub=.12,rotor=.08)


class SampleTests(unittest.TestCase):
    def test_axis_depth_phase_and_contact(self):
        data,fit,meshes,heights=fixture()
        self.assertFalse(fit['review'])
        local,work,frames,out,proof=clip(data,fit,meshes,heights)
        self.assertEqual(list(frames),['hub','rotor'])
        self.assertEqual(len(local['cuts']),1)
        self.assertGreater(proof['hub']['stl_z_layers_removed'],0)
        self.assertEqual(proof['rotor']['stl_z_layers_removed'],0)
        for n in out:
            self.assertLess(out[n].volume,meshes[n].volume)
            self.assertTrue(out[n].is_volume)
            self.assertLess(proof[n]['max_vertex_shift_mm'],1.e-6)
            self.assertLess(proof[n]['protected_loss_mm3'],1.e-5)
            self.assertAlmostEqual(out[n].bounds[0,2]-meshes[n].bounds[0,2],
                proof[n]['stl_z_layers_removed']*heights[n])
        self.assertLess(proof['hub']['axis_stl'][2],.99)
        actual={n:to_solid(s).transform(np.linalg.inv(frames[n])[:3]) for n,s in out.items()}
        results=_path(actual['rotor'],actual['hub'],work['checks'][0],fit['nozzle_mm'])
        self.assertTrue(all(r['peak_rigid_mm3']<1.e-5 and r['seated_cam_mm3']>0 for r in results))

    def test_wrong_interface_and_stale_frames(self):
        data,fit,meshes,heights=fixture()
        with self.assertRaisesRegex(ValueError,'no matching'):
            clip(data,fit,meshes,heights,'other')
        data['parts']['rotor']['model_to_stl'][1][3]+=.05
        with self.assertRaisesRegex(ValueError,'frame differs'):
            clip(data,fit,meshes,heights)
        fit['checks'][0]['status']='review'
        with self.assertRaisesRegex(ValueError,'no matching'):
            clip(data,fit,meshes,heights)
