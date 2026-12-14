"""Regression checks for the non-destructive E orientation experiment."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from orientation_variants import alternative
from physical_review import print_screen


class OrientationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kit = Path(tmp.name)

    def write(self, file, value):
        (self.kit/file).write_text(json.dumps(value), encoding="utf-8")

    def synthetic(self, side=10, angles=(31, 26, 7)):
        transform = tm.transformations.euler_matrix(*np.radians(angles), axes="sxyz")
        mesh = tm.creation.box([side]*3)
        mesh.apply_transform(transform)
        transform[2, 3] = -mesh.bounds[0, 2]
        mesh.apply_translation(transform[:3, 3])
        mesh.export(self.kit/"body.stl")
        mesh = tm.load_mesh(self.kit/"body.stl")
        part = dict(size_mm=mesh.extents.tolist(), volume_mm3=mesh.volume, triangles=len(mesh.faces),
                    model_to_stl=transform.tolist())
        source = "c"*64
        plan = dict(version=4, source_sha256=source, print_rotations_deg=dict(body=angles, head=[0]*3),
                    cuts=[dict(parent="body", child="head", joints=[dict(type="ball")]),
                          dict(parent="head", child="cap", joints=[dict(type="swivel")])],
                    holding_nmm={"head": 2., "cap": 1.})
        self.write("plan.json", plan)
        self.write("assembly.json", dict(source_sha256=source, parts=dict(body=part), build_volume_mm=[256]*3))
        self.write("physical_review.json", dict(source_sha256=source, printability=print_screen({"body":mesh})))

    def test_rotation_in_original_model_frame_and_changed_measurements(self):
        self.synthetic()
        before = (self.kit/"plan.json").read_bytes()
        plan, result = alternative(self.kit)
        self.assertEqual((self.kit/"plan.json").read_bytes(), before)
        self.assertEqual(result["changed"], ["body"])
        self.assertEqual(result["invalidated_joints"], ["head"])
        self.assertEqual(result["removed_legacy_nmm"], {"head": 2.})
        self.assertEqual(plan["holding_nmm"], {"cap": 1.})
        self.assertEqual(plan["print_rotations_deg"]["head"], [0]*3)
        # A tilted cube must end on one of the six original faces.
        angles = plan["print_rotations_deg"]["body"]
        matrix = tm.transformations.euler_matrix(*np.radians(angles), axes="sxyz")
        self.assertAlmostEqual(max(abs(matrix[2, :3])), 1.)
        self.assertAlmostEqual(result["parts"]["body"]["selected"]["flat_mm2"], 100., places=3)

    def test_no_flags_and_failed_search_leave_plan_alone(self):
        self.synthetic(angles=(0, 0, 0))
        _, result = alternative(self.kit)
        self.assertEqual(result["flagged"], [])
        self.synthetic(side=1)
        plan, result = alternative(self.kit)
        self.assertEqual(result["unresolved"], ["body"])
        self.assertEqual(result["changed"], [])
        self.assertEqual(plan, json.loads((self.kit/"plan.json").read_text()))

    def test_stale_rotation_and_source_are_rejected(self):
        self.synthetic()
        plan = json.loads((self.kit/"plan.json").read_text())
        plan["print_rotations_deg"]["body"] = [0, 0, 0]
        self.write("plan.json", plan)
        with self.assertRaisesRegex(ValueError, "stale print rotation"):
            alternative(self.kit)
        plan["source_sha256"] = "b"*64
        self.write("plan.json", plan)
        with self.assertRaisesRegex(ValueError, "must match"):
            alternative(self.kit)


if __name__ == "__main__":
    unittest.main()
