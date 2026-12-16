"""Independent, uncut shapes for wide deltoids, large gloves and refusal cases."""
from pathlib import Path
import sys
import unittest
from dataclasses import replace

import manifold3d as md
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))

from adaptive_planner import initial
from adaptive_shoulder import _broad_root, _glove_support, recover_gloves
from assembly_geometry import build
from assembly_landmarks import scan


def suited_figure():
    # A plain test cylinder with two sleeves. Only the exterior is supplied.
    s = md.Manifold.cylinder(110, 18, circular_segments=48).translate([0, 0, 70])
    for side in (-1, 1):
        s += md.Manifold.cylinder(76, 8, circular_segments=32).translate([10*side, 0, 0])
    profile = [(0, 12), (10.5, 12), (11.2, 21), (11.3, 24), (9, 30), (8.3, 37),
               (9.9, 46), (7.2, 53), (6.1, 57), (6.1, 60), (8, 65), (8, 72),
               (5.7, 75), (2, 77), (0, 77)]
    arm = md.CrossSection([np.array(profile)]).revolve(40)
    for side in (-1, 1):
        s += arm.rotate((0, 90*side, 0)).translate((0, 0, 125))
    return s.translate([25, -41, 18])


def propose(source, regions):
    return initial(source, [256]*3, regions, 1.2, False, None)


class WideShoulderTests(unittest.TestCase):
    def test_recover_pair_and_preserve_hierarchy(self):
        source = suited_figure()
        plan, records, skipped = propose(source, ["shoulders", "wrists"])
        self.assertFalse(skipped)
        self.assertEqual(2, sum(bool(r.get("broad_root_confirmed")) for r in records))
        self.assertEqual(2, sum("verified_arm" in r for r in records))
        a = build(source, plan)
        self.assertEqual(5, len(a.parts))
        for side in ["pos_x", "neg_x"]:
            self.assertIn("upper_arm_"+side, a.parts)
            wrist = next(c for c in plan["cuts"] if c["child"]=="hand_"+side)
            self.assertEqual(wrist["parent"], "upper_arm_"+side)

    def test_no_unrequested_wrists(self):
        source = suited_figure()
        plan, records, skipped = propose(source, ["shoulders"])
        self.assertFalse(skipped)
        self.assertEqual({"upper_arm_neg_x", "upper_arm_pos_x"},
                         {c["child"] for c in plan["cuts"]})

    def test_wrist_recovery_requires_verified_arm_and_rejection(self):
        source = suited_figure()
        empty = dict(version=1, cuts=[])
        report = dict(decisions=[], skipped=[dict(landmark="wrist_pos_x", reasons=["extremity outside hand scale"])])
        recover_gloves(source, empty, report, False)
        self.assertFalse(empty["cuts"])
        plan, _, _ = propose(source, ["shoulders"])
        report["skipped"][0]["reasons"] = ["insufficient stock for fixed joint"]
        recover_gloves(source, plan, report, False)
        self.assertFalse(report["decisions"])
        self.assertEqual(2, len(plan["cuts"]))

    def test_missing_root_weak_valley_or_reversed_arm_rejected(self):
        source = suited_figure()
        plan, _, _ = propose(source, ["shoulders"])
        a = build(source, plan)
        cut = next(c for c in plan["cuts"] if c["child"]=="upper_arm_pos_x")
        arm = a.parts[cut["child"]]
        hit = scan(source, ("wrists",))["wrist_pos_x"][0]
        self.assertFalse(_broad_root([[]]*5, 5, hit.section, hit.section.center, 180, 1))
        self.assertFalse(_broad_root([[]]*2, 2, hit.section, hit.section.center, 180, 1))
        for k in ("recess", "score", "lip"):
            with self.assertRaisesRegex(ValueError, "valley"):
                _glove_support(arm, cut, replace(hit, **{k:0}), 180)
        with self.assertRaisesRegex(ValueError, "diverges"):
            _glove_support(arm, dict(cut, normal=[-1,0,0]), hit, 180)
