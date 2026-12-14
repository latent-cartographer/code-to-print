"""V4.1 body-frame stance screening and print-frame local witnesses."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

import manifold3d as md
import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from articulated_build import moving_cut
from assembly_geometry import Assembly
from physical_review import review_kit, standing_screen, print_screen, support_margin
from split_for_print import export


def box(size, pos):
    return tm.creation.box(size).apply_translation(pos)


def stance(meshes, dz=0, requirement="biped"):
    mats = {k: np.eye(4) for k in meshes}
    if dz:
        mats["shin_pos_x"][2, 3] = dz
    parts = {k: dict(model_to_stl=np.eye(4)) for k in meshes}
    return standing_screen(meshes, parts, mats, requirement)


class StanceChecks(unittest.TestCase):
    def test_signed_distance_even_outside_a_corner(self):
        xy = np.array([[0,0], [6,0], [6,10], [0,10]])
        self.assertEqual(support_margin(xy, [3,3]), 3)
        self.assertEqual(support_margin(xy, [9,14]), -5)
        self.assertIsNone(support_margin(xy[:2], [0,0]))

    def test_low_band_and_off_floor_pose(self):
        m = dict(shin_neg_x=box([4,8,10],[-8,0,5]), shin_pos_x=box([4,8,10],[8,0,5]))
        r = stance(m, .25)
        self.assertEqual(r["rest"]["margin_mm"], 4)
        self.assertEqual(r["rest"]["status"], "within")
        self.assertEqual(r["pose"]["status"], "insufficient_contact")
        self.assertEqual(r["pose"]["contact_feet"], 1)
        self.assertAlmostEqual(r["pose"]["foot_delta_mm"], .25)
        self.assertLess(r["pose"]["margin_mm"], 0)
        self.assertEqual(r["pose"]["sensitivity"][-1]["contact_feet"], 2)
        for req in ("stand", "handheld"):
            self.assertEqual(stance(m,2.,req)["pose"]["status"], "not_applicable")
        with self.assertRaises(ValueError):
            stance(m,0.,"unrecognized")
        m["body"] = box([20,40,20],[0,15,20])
        self.assertEqual(stance(m)["rest"]["status"], "outside")

    def test_identify_feet_even_without_knee_cuts(self):
        leg = md.Manifold.cube([4,6,12], center=True)
        arch = (leg.translate([-6,0,6]) + leg.translate([6,0,6])
                + md.Manifold.cube([16,6,3],center=True).translate([0,0,12]))
        raw = arch.to_mesh()
        body = tm.Trimesh(raw.vert_properties[:,:3], raw.tri_verts)
        r = stance({"body":body})
        self.assertEqual(r["foot_method"], "lower_8pct_components")
        self.assertEqual(r["rest"]["contact_feet"], 2)
        self.assertFalse(r["physically_verified"])
        self.assertEqual(stance({"body":box([6,6,6],[0,0,3])})["rest"]["status"], "unknown")

    def test_print_frame_multiple_sections(self):
        base = box([10,4,20],[0,0,10])
        data = print_screen(dict(base=base))
        sample = data["parts"]["base"]
        self.assertEqual(sample["flat_mm2"], 40)
        for s in sample["sections"]:
            self.assertEqual(s["area_mm2"],40)
            self.assertEqual(s["islands"],1)
            self.assertEqual(s["margin_mm"],2)
        self.assertEqual(data["com_outside_at_z_010"],[])
        with self.assertRaises(ValueError):
            print_screen(dict(flying=base.apply_translation([0,0,1])))


class WitnessChecks(unittest.TestCase):
    def kit(self, root, kind):
        source = md.Manifold.cube([14,14,44], center=True)
        assembly = Assembly({"body":source})
        cut = dict(parent="body", child="arm", normal=[0,0,1], x_axis=[1,0,0],
                   origin_mm=[0,0,0], joints=[dict(type=kind)])
        moving_cut(assembly, cut, 1.2)
        plan = dict(version=4, cuts=[cut], print_rotations_deg={"body":[0,90,0], "arm":[0,0,0]})
        export(assembly, plan, root, [256]*3, "f"*64, original=source)
        poses = {k:np.eye(4).tolist() for k in assembly.parts}
        report = dict(source_sha256="f"*64, pose=dict(transforms=poses))
        (root/"motion_report.json").write_text(json.dumps(report))
        (root/"fit").mkdir()
        (root/"fit"/"keep.txt").write_text("keep")

    def test_witnesses_cut_from_real_stls_keep_axes_and_fit(self):
        for kind in ("ball","swivel","hinge"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                self.kit(root, kind)
                result = review_kit(root)
                self.assertEqual(result, json.loads((root/"physical_review.json").read_text()))
                self.assertEqual((root/"fit/keep.txt").read_text(), "keep")
                local = result["local_fit"]
                self.assertEqual(local["part_count"], 2)
                self.assertEqual(local["plate_count"], 1)
                self.assertEqual(local["skipped"], [])
                scene = tm.load_scene(root/local["plates"][0])
                pair, = local["pairs"]
                self.assertEqual(set(scene.geometry), set(pair["parts"]))
                for name, info in pair["parts"].items():
                    src = root/(info["original_part"]+".stl")
                    self.assertEqual(info["source_stl_sha256"], hashlib.sha256(src.read_bytes()).hexdigest())
                    sample = tm.load_mesh(root/"local_fit"/(name+".stl"))
                    self.assertEqual(sample.body_count,1)
                    self.assertLess(sample.volume,tm.load_mesh(src).volume)
                    self.assertLess(info["protected_difference_mm3"],.001)
                    self.assertAlmostEqual(sample.bounds[0,2],0,places=5)
                    parent = name.endswith("_parent")
                    expected = (180 if parent else 90) if kind=="hinge" else (90 if parent else 180)
                    self.assertAlmostEqual(info["angle_from_up_deg"],expected)
                    if not parent and kind != "hinge":
                        self.assertAlmostEqual(info["sample_reference_z_mm"],0,places=4)

    def test_unrelated_stl_does_not_get_a_witness(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.kit(root, "ball")
            box([5,6,7],[0,0,3.5]).export(root/"body.stl")
            with self.assertRaisesRegex(ValueError, "differs"):
                review_kit(root)
            self.assertFalse((root/"local_fit").exists())


if __name__ == "__main__":
    unittest.main()
