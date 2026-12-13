"""Reproducible arm geometry, no character assets."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from adaptive_shoulder import propose_shoulders
from assembly_geometry import Solid, build


def fixture(sides, shift=(0, 0, 0)):
    source = Solid.cylinder(180, 18, circular_segments=48)
    cuts = []

    def cut(parent, child, normal, xyz):
        cuts.append(dict(parent=parent, child=child, normal=normal,
                         origin_mm=[p+t for p, t in zip(xyz, shift)],
                         joints=[dict(type="d_peg", diameter_mm=4, depth_mm=4)]))

    cut("body", "torso", [0, 0, 1], [0, 0, 97])
    for side, dx in sides:
        arm = Solid.cylinder(43, 7, circular_segments=36).rotate([0, 90*dx, 0])
        source += arm.translate([dx*14, 0, 125])
        cut("torso", "hand_"+side, [dx, 0, 0], [dx*43, 0, 125])
    return source.translate(shift), dict(version=1, cuts=cuts)


class ShoulderTests(unittest.TestCase):
    def test_both_shoulders_reparent_wrists_after_translation(self):
        sides = [("pos_x", 1), ("neg_x", -1)]
        source, fixed = fixture(sides, (271, -130, -33))
        before = deepcopy(fixed)
        result, decisions, skipped = propose_shoulders(source, fixed)
        self.assertEqual(fixed, before)
        self.assertFalse(skipped)
        self.assertEqual(len(decisions), 2)
        json.dumps((result, decisions, skipped), allow_nan=False)
        assembly = build(source, result)
        order = [cut["child"] for cut in assembly.cuts]
        for side, sign in sides:
            arm = "upper_arm_"+side
            wrist = order.index("hand_"+side)
            self.assertLess(order.index(arm), wrist)
            self.assertEqual(assembly.cuts[wrist]["parent"], arm)
            decision = next(d for d in decisions if d["child"] == arm)
            self.assertGreater(decision["area_mm2"], 100)
            self.assertGreater(decision["perimeter_mm"], 35)
            self.assertGreater(decision["normal"][0]*sign, .5)
            self.assertTrue(0 <= decision["rim_under_lip_pct"] <= 100)

    def test_short_shoulder_pad_is_not_an_arm(self):
        source, fixed = fixture([])
        source += Solid.sphere(8, 32).translate([19, 0, 125])
        result, decisions, skipped = propose_shoulders(source, fixed)
        self.assertEqual(result, fixed)
        self.assertFalse(decisions)
        self.assertEqual(len(skipped), 2)
        self.assertTrue(all(s["reasons"] for s in skipped))
        build(source, result)

    def test_single_arm_without_wrist_or_waist(self):
        source, fixed = fixture([("neg_x", -1)])
        fixed["cuts"] = [dict(fixed["cuts"][0], child="head", origin_mm=[0, 0, 154])]
        result, decisions, skipped = propose_shoulders(source, fixed)
        self.assertEqual([d["landmark"] for d in decisions], ["shoulder_neg_x"])
        self.assertEqual([s["landmark"] for s in skipped], ["shoulder_pos_x"])
        self.assertEqual(result["cuts"][-1]["parent"], "body")
        build(source, result)

    def test_oblique_reach_with_only_shoulders_enabled(self):
        source = Solid.cylinder(180, 18, circular_segments=48)
        arm = Solid.cylinder(43, 7, circular_segments=36).rotate((0, 90, 0))
        source += arm.translate((14, 0, 125)).rotate((0, 0, -30))
        result, decisions, _ = propose_shoulders(source, dict(version=1, cuts=[]))
        self.assertEqual([d["landmark"] for d in decisions], ["shoulder_pos_x"])
        self.assertLess(decisions[0]["normal"][1], -.25)
        self.assertEqual(set(build(source, result).parts), {"body", "upper_arm_pos_x"})

    def test_shoulders_can_survive_empty_wrist_search(self):
        from adaptive_planner import initial
        from test_auto_assembly import model
        source = model() + Solid.cylinder(43, 7, circular_segments=36).rotate((0, 90, 0)).translate((14, 0, 125))
        fixed, decisions, skipped = initial(source, [256]*3, ("wrists", "shoulders"), 1.2, False, None)
        self.assertEqual([d["child"] for d in decisions], ["upper_arm_pos_x"])
        self.assertIn("wrist_pos_x", {s["landmark"] for s in skipped})
        self.assertIn("upper_arm_pos_x", build(source, fixed).parts)

    def test_does_not_orphan_a_crossed_wrist(self):
        source, fixed = fixture([("pos_x", 1)])
        fixed["cuts"][1]["child"] = "hand_neg_x"
        result, decisions, skipped = propose_shoulders(source, fixed)
        self.assertEqual(result, fixed)
        self.assertFalse(decisions)
        self.assertTrue(skipped[1]["candidates"])
        build(source, result)


if __name__ == "__main__":
    unittest.main()
