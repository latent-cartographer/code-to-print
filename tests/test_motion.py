"""Independent motion checks using small solids on ideal pivots, no character assets."""
from pathlib import Path
import sys
import unittest

import manifold3d as md
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from assembly_geometry import Assembly
from articulated_motion import analyze, check_pose, collision, pose_matrices


def box(x, y=0, z=0, size=.5):
    return md.Manifold.cube([size]*3, center=True).translate([x, y, z])


def orbital_box(deg):
    return box(30).rotate([0, 0, deg])


def link(parent, child, center=(0, 0, 0), kind="ball", **extra):
    return dict(parent=parent, child=child, origin_mm=list(center),
                normal=[0, 0, 1], x_axis=[1, 0, 0],
                joints=[dict(type=kind, center_mm=list(center), **extra)])


class MotionTests(unittest.TestCase):
    def test_descendant_hits_a_nonadjacent_stop_before_the_endpoint(self):
        rig = Assembly({"body": box(-70), "arm": box(10), "tip": orbital_box(0),
                        "stop": orbital_box(20)},
                       [link("body", "arm"), link("arm", "tip", kind="peg"),
                        link("body", "stop", kind="peg")])
        report = analyze(rig, step=5)
        self.assertEqual(report["neutral"]["pairs"], 6)
        joint = report["motion"][0]
        self.assertEqual(set(joint["moving"]), {"arm", "tip"})
        yaw = next(a for a in joint["axes"] if a["label"] == "Z")
        self.assertEqual((yaw["min_deg"], yaw["max_deg"]), (-90., 15.))
        self.assertEqual(yaw["samples"], 1 + 18 + 4)
        hit, = yaw["first_blocked"]
        self.assertEqual((hit["moving"], hit["fixed"], hit["deg"]), ("tip", "stop", 20.))
        self.assertAlmostEqual(hit["overlap_mm3"], .5**3)
        # Motion beyond a collision is not accepted even when the endpoint is clear.
        self.assertEqual(collision(orbital_box(90), rig.parts["stop"]), 0)
        with self.assertRaisesRegex(ValueError, "outside sampled range"):
            check_pose(rig, report, {"arm": {"Z": 90}})

    def test_nested_pivots_and_dowel_follow_their_owners(self):
        rig = Assembly({"body": box(-70), "arm": box(6), "hand": box(14),
                        "tag": box(18), "pin": box(16)},
                       [link("body", "arm", (2, 0, 0)), link("arm", "hand", (10, 0, 0)),
                        link("hand", "tag", kind="dowel", pin="pin")])
        report = analyze(rig, step=5)
        pose = check_pose(rig, report, {"arm": {"Z": 90}, "hand": {"Z": -90}})
        # First pivot maps (10,0) to (2,8). The two rotations cancel at the wrist.
        for name, x, final in [("body", -70, [-70, 0]), ("arm", 6, [2, 4]),
                               ("hand", 14, [6, 8]), ("pin", 16, [8, 8]), ("tag", 18, [10, 8])]:
            matrix = np.array(pose["transforms"][name])
            np.testing.assert_allclose(matrix @ [x, 0, 0, 1], [*final, 0, 1], atol=1e-9)

    def test_simultaneous_motion_can_hit_with_two_safe_endpoints(self):
        rig = Assembly({"body": box(-70), "left": orbital_box(-15), "right": orbital_box(15)},
                       [link("body", "left"), link("body", "right")])
        report = analyze(rig, step=5)
        angles = {"left": {"Z": 20}, "right": {"Z": -20}}
        for name, angle in angles.items():
            check_pose(rig, report, {name: angle})
        end = pose_matrices(rig, report["motion"], angles)
        self.assertEqual(collision(rig.parts["left"].transform(end["left"][:3]),
                                   rig.parts["right"].transform(end["right"][:3])), 0)
        with self.assertRaisesRegex(ValueError, "pose collision.*step 3/4"):
            check_pose(rig, report, angles)

    def test_gravity_bound_uses_descendant_mass_lever_and_units(self):
        # Two 1 cm³ cubes, COM at x=30, ball at x=5 mm. Body mass is irrelevant.
        rig = Assembly({"body": box(-70, size=12), "arm": box(20, size=10),
                        "hand": box(40, size=10)},
                       [link("body", "arm", (5, 0, 0)), link("arm", "hand", kind="peg")])
        expected = 2*1.24/1000 * 9.80665 * 25
        torque = analyze(rig, step=5)["motion"][0]["holding"]
        self.assertAlmostEqual(torque["solid_mass_g"], 2.48)
        self.assertAlmostEqual(torque["gravity_bound_nmm"], expected, places=5)
        self.assertIsNone(torque["ratio"])
        measured = analyze(rig, step=5, holding={"arm": 2*expected})["motion"][0]["holding"]
        self.assertAlmostEqual(measured["measured_nmm"], 2*expected)
        self.assertEqual(measured["ratio"], 2.)

    def test_bad_data_and_neutral_overlap(self):
        rig = Assembly({"body": box(-70), "arm": box(15)}, [link("body", "arm")])
        for step in (0, .9, 5.1, True, float("nan"), float("inf")):
            with self.subTest(step=step), self.assertRaises(ValueError):
                analyze(rig, step=step)
        for holding in ([], {"arm": -1}, {"leg": 1}, {"arm": float("nan")}):
            with self.subTest(holding=holding), self.assertRaises(ValueError):
                analyze(rig, step=5, holding=holding)
        report = analyze(rig, step=5)
        for pose in ([], {"leg": {}}, {"arm": []}, {"arm": {"R": 1}},
                     {"arm": {"X": 37}}, {"arm": {"Z": float("nan")}}):
            with self.subTest(pose=pose), self.assertRaises(ValueError):
                check_pose(rig, report, pose)
        rig.parts["arm"] = rig.parts["body"]
        with self.assertRaisesRegex(ValueError, "neutral overlap"):
            analyze(rig, step=5)


if __name__ == "__main__":
    unittest.main()
