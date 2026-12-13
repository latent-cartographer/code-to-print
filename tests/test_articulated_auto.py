"""Exercise auto planning and full STL export on generated bodies only."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import manifold3d as md
import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from articulated_build import from_fixed
from split_for_print import run
from test_auto_assembly import model


class ArticulatedPlannerTests(unittest.TestCase):
    def test_narrow_neck_uses_smaller_socket_without_lowering_wall(self):
        solid = md.Manifold.cylinder(46, 6.10, circular_segments=64, center=True)
        fixed = dict(expected_size_mm=[12.2, 12.2, 46], min_wall_mm=1.2, cuts=[dict(
            parent="body", child="head", normal=[0, 0, 1], x_axis=[1, 0, 0],
            origin_mm=[0., 0., 0.], joints=[dict(type="d_peg", diameter_mm=4, depth_mm=3)])])
        a, plan, data = from_fixed(solid, fixed, [256]*3)
        self.assertFalse(data["fallback"])
        self.assertEqual(plan["cuts"][0]["joints"][0]["options"]["diameter_mm"], 5.5)
        self.assertEqual(a.cuts[0]["joints"][0]["min_wall_mm"], 1.2)

    def test_auto_and_replay_on_upright_solid(self):
        # Symmetric poles in the socket produce tiny slivers. Their vertices
        # may coincide at STL precision. Both files must still be closed.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, review, full = root/"figure.stl", root/"review", root/"kit"
            raw = model().to_mesh()
            tm.Trimesh(raw.vert_properties[:, :3], raw.tri_verts, process=False).export(source)
            original = source.read_bytes()
            result = run(source, None, review, articulate=True, waist_ball=True, preview=True, step=5)
            self.assertEqual([m["child"] for m in result["motion"]], ["torso", "head"])
            self.assertEqual({m["child"] for m in result["fallback"]}, {"shin_neg_x", "shin_pos_x"})
            self.assertFalse(list(review.glob("*.stl")))
            report = run(source, review/"plan.json", full)
            replay = json.loads((full/"motion_report.json").read_text())
            self.assertEqual(result["motion"], replay["motion"])
            self.assertEqual(report["version"], 3)
            self.assertEqual(report["reassembly"]["pairs"], 10)
            self.assertTrue(all(p["watertight"] for p in report["parts"].values()))
            for name in ("body", "torso"):
                mesh = tm.load_mesh(full/(name+".stl"))
                self.assertTrue(mesh.is_volume)
                self.assertTrue(np.all(np.diff(np.sort(mesh.faces, axis=1), axis=1) > 0))
            self.assertEqual(source.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
