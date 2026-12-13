"""Small analytic rigs for V4 joint selection, gravity loads and fixed fallback."""
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from assembly_geometry import Assembly, Solid
from articulated_motion import analyze, analyze_joint, check_pose, preview_pose


def cube(x, y=0, z=0, size=10):
    return Solid.cube([size] * 3, center=True).translate((x, y, z))


def link(child, kind="swivel", normal=(0, 0, 1), center=(0, 0, 0), parent="body"):
    return dict(parent=parent, child=child, origin_mm=list(center), normal=list(normal),
                x_axis=[1, 0, 0], joints=[dict(type=kind, center_mm=list(center))])


class AdaptiveMotionTests(unittest.TestCase):
    def test_swivel_local_z_and_head_preview(self):
        rig = Assembly({"body": cube(-95), "head": cube(25), "hat": cube(25, 20)},
                       [link("head", normal=(0, 1, 0), center=(5, 0, 0)),
                        link("hat", "peg", parent="head")])
        report = analyze(rig, step=5, density=.8)
        joint, = report["motion"]
        self.assertEqual(joint, analyze_joint(rig, "head", 5, .8))
        self.assertEqual(joint["holding"]["solid_mass_g"], 1.6)
        axis, = joint["axes"]
        self.assertEqual((axis["label"], axis["axis"]), ("Z", [0, 1, 0]))
        self.assertEqual((axis["min_deg"], axis["max_deg"], axis["samples"]), (-90., 90., 37))
        self.assertEqual(set(preview_pose(rig, report)["angles_deg"]["head"]), {"Z"})
        pose = check_pose(rig, report, {"head": {"Z": 90}})
        hat = np.array(pose["transforms"]["hat"])
        np.testing.assert_allclose(hat @ [25, 20, 0, 1], [5, 20, -20, 1], atol=1e-9)
        for bad in ({"X": 1}, {"Z": -91}, {"Z": 91}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_pose(rig, report, {"head": bad})

    @patch("articulated_hinge.hardware_solids", return_value={})
    def test_neutral_and_worst_gravity_moments(self, _hardware):
        # A 1 cm³ mass at (3, 4, 12) mm relative to its pivot. Ideal hinges
        # isolate gravity from the separate purchased fastener geometry.
        for kind, normal, worst, neutral in [
                ("ball", (0, 0, 1), 13, 5),
                ("swivel", (0, 0, 1), 5, 0),
                ("swivel", (0, 1, 0), math.hypot(3, 12), 3),
                ("hinge", (0, 0, 1), math.hypot(4, 12), 4)]:
            with self.subTest(kind=kind, normal=normal):
                rig = Assembly({"body": cube(-95), "arm": cube(13, 4, 12)},
                               [link("arm", kind, normal, center=(10, 0, 0))])
                weight = 1.5 * .00980665
                report = analyze(rig, step=5, holding={"arm": 2 * worst * weight}, density=1.5)
                load = report["motion"][0]["holding"]
                self.assertEqual(load["density_g_cm3"], 1.5)
                self.assertAlmostEqual(load["gravity_bound_nmm"], worst * weight, places=5)
                self.assertAlmostEqual(load["neutral_gravity_nmm"], neutral * weight, places=5)
                self.assertEqual(load["ratio"], 2)

    def test_single_joint_does_not_sweep_unrelated_blocked_pivot(self):
        parts = {"body": cube(-95), "head": cube(-40), "jammed": cube(25, size=.5)}
        cuts = [link("head"), link("jammed")]
        for name, angle in [("left", 5), ("right", -5)]:
            parts[name] = parts["jammed"].rotate([0, 0, angle])
            cuts.append(link(name, "peg"))
        rig = Assembly(parts, cuts)
        with self.assertRaisesRegex(ValueError, "jammed blocked"):
            analyze(rig, step=5)
        with patch("articulated_motion.neutral_check") as neutral:
            self.assertEqual(analyze_joint(rig, "head", step=5)["child"], "head")
            neutral.assert_not_called()
        with self.assertRaisesRegex(ValueError, "jammed blocked"):
            analyze_joint(rig, "jammed", step=5)
        for target in ("unknown", "left"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                analyze_joint(rig, target)

    def test_fixed_fallback_remains_checked(self):
        rig = Assembly({"body": cube(-95), "tip": cube(0)}, [link("tip", "peg")])
        with self.assertRaisesRegex(ValueError, "no movable joint"):
            analyze(rig)
        report = analyze(rig, allow_fixed=True)
        self.assertEqual((report["motion"], report["samples"]), ([], 0))
        pose = check_pose(rig, report, {})
        self.assertEqual(preview_pose(rig, report), pose)
        self.assertEqual(pose["transforms"], {name: np.eye(4).tolist() for name in rig.parts})
        with self.assertRaisesRegex(ValueError, "unknown pose target"):
            check_pose(rig, report, {"tip": {"Z": 0}})
        rig.parts["tip"] = rig.parts["body"]
        with self.assertRaisesRegex(ValueError, "neutral overlap"):
            analyze(rig, allow_fixed=True)

    def test_invalid_density_and_sampling(self):
        rig = Assembly({"body": cube(-95), "arm": cube(0)}, [link("arm")])
        for density in (0, -1, True, "1.2", float("nan"), float("inf")):
            with self.subTest(density=density):
                with self.assertRaises(ValueError):
                    analyze(rig, density=density)
                with self.assertRaises(ValueError):
                    analyze_joint(rig, "arm", density=density)
        for step in (0, 6, True, float("nan")):
            with self.subTest(step=step), self.assertRaises(ValueError):
                analyze_joint(rig, "arm", step=step)


if __name__ == "__main__":
    unittest.main()
