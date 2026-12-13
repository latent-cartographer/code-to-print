"""The same candidates must respond to shape, user goals and measured fit."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import manifold3d as md
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from adaptive_planner import compare, plan_adaptive
from adaptive_scoring import coverage, settings
from assembly_geometry import Assembly

CUT = dict(parent="body", child="head", origin_mm=[0, 0, 0], normal=[0, 0, 1], x_axis=[1, 0, 0],
           joints=[dict(type="d_peg", diameter_mm=3, depth_mm=3)])
BED = np.array([240., 240., 256.])


def candidates(config, width=14):
    a = Assembly({"body": md.Manifold.cube([width, width, 44], center=True)})
    decision, options = compare(a, CUT, config, {}, 1.2, BED, 5.)
    assert len(a.parts) == 1 and not a.cuts and not a.guards and not a.pin_axes
    return options[0][0]["type"] if options else None, {r["id"]: r for r in decision["candidates"]}


class ScoreTests(unittest.TestCase):
    def test_weighted_directions_and_normalization(self):
        self.assertEqual(coverage({"X": [0, 60]}, {"X": [-90, 0]}), 0)
        self.assertEqual(coverage({"X": [-10, 10], "Z": [-90, 90]}, {"X": [-90, 90]}), .5)
        self.assertEqual(coverage({"Z": [-60, 60]}, {"Z": [-90, 90]}), 1)
        for profile in ("balanced", "mobility", "printability", "display"):
            self.assertAlmostEqual(sum(settings(profile)["weights"].values()), 1.)

    def test_same_geometry_different_goals(self):
        kind, rows = candidates(settings("mobility"))
        self.assertEqual(kind, "ball")
        for row in rows.values():
            if row["status"] != "ok":
                continue
            total = sum(settings("mobility")["weights"][k]*v for k, v in row["metrics"].items())
            self.assertAlmostEqual(total, row["score"], places=2)
        self.assertEqual(candidates(settings("display"))[0], "d_peg")
        self.assertEqual(candidates(settings("mobility"), width=6.5)[0], "d_peg")

    def test_custom_axis_selects_another_mechanism(self):
        cfg = settings("mobility")
        cfg["targets"] = {"head": {"X": [0, 90]}}
        self.assertEqual(candidates(cfg)[0], "hinge")
        cfg["targets"] = {"head": {"Z": [-90, 90]}}
        self.assertEqual(candidates(cfg)[0], "swivel")

    def test_measured_torque_applies_to_its_candidate_only(self):
        cfg = settings("mobility")
        cfg["holding_nmm"] = {"head": {"ball-6": 0., "ball-5.5": 50.}}
        _, rows = candidates(cfg)
        self.assertEqual(rows["ball-6"]["status"], "rejected")
        self.assertIn("margin", rows["ball-6"]["reason"])
        self.assertEqual(rows["ball-5.5"]["metrics"]["load"], 100.)
        self.assertIsNone(rows["swivel-5"]["measured_nmm"])

    def test_prefs_validation_and_material(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"prefs.json"
            for obj in ({"material":"custom"}, {"nozzle_mm":True}, {"nozzle_mm":float("nan")},
                        {"density_g_cm3": -1}, {"min_hold_ratio":.5}, {"targets":{"x":{"Z":[1,1]}}},
                        {"targets":{"x":{"K":[-1,1]}}}, {"weights":{}}, {"allow_hardware":1},
                        {"holding_nmm":{"head":{"ball-6":-1}}}, {"required":{"head":"fake"}}):
                path.write_text(json.dumps(obj))
                with self.subTest(obj=obj), self.assertRaises(ValueError):
                    settings(path=path)
            path.write_text('{"material":"custom","density_g_cm3":1.41}')
            self.assertEqual(settings(path=path)["density_g_cm3"], 1.41)

    def test_absent_requested_site_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp)/"baseline.json"
            prefs = Path(tmp)/"prefs.json"
            baseline.write_text(json.dumps(dict(version=1, cuts=[CUT])))
            prefs.write_text('{"required":{"absent":"fixed"}}')
            with self.assertRaisesRegex(ValueError, "absent"):
                plan_adaptive(md.Manifold.cube([14, 14, 44], center=True), [256]*3, regions=[],
                              wall=1.2, magnetic=False, step=3, preferences=prefs, baseline=baseline)


if __name__ == "__main__":
    unittest.main()
