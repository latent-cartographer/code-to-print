"""V4.1 reproduction of the review's pose, torque and measurement-binding cases."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import manifold3d as md
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from adaptive_planner import SearchExhausted
from adaptive_scoring import settings
from articulated_io import prepare
from articulated_motion import check_pose
from joint_acceptance import measurement_template
import split_for_print

CUT = dict(parent="body", child="head", origin_mm=[0, 0, 0], normal=[0, 0, 1], x_axis=[1, 0, 0],
           joints=[dict(type="d_peg", diameter_mm=3, depth_mm=3)])
CAP = dict(CUT, parent="head", child="hat", origin_mm=[0, 0, 25])
PROCESS = dict(printer="A1", layer_height_mm=.12, profile_sha256="a"*64,
               material_lot="synthetic", postprocess="none")
BALL = dict(required={"head": "ball"}, process=PROCESS)


class Planner41Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def save(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value), encoding="utf8")
        return path

    def solve(self, cfg=None, pose=None, plan=None, two=False):
        solid = md.Manifold.cube([14, 14, 80 if two else 44], center=True)
        baseline = self.save("baseline.json", dict(version=1, cuts=[CUT, CAP] if two else [CUT]))
        pose_path = self.save("pose.json", pose) if pose is not None else None
        prefs = self.save("prefs.json", cfg or {})
        _, result, report = prepare(solid, "f"*64, [256]*3, plan, (), 1.2, False, False, 5, pose_path,
                                    adaptive=plan is None, preferences=prefs, baseline=baseline)
        return result, report

    def test_pose_axes_are_required_and_replayed(self):
        cfg = dict(required={"head": "moving"}, profile="display")
        request = {"head": {"X": 10, "Z": 30}}
        plan, report = self.solve(cfg, request)
        self.assertEqual(report["selection"]["decisions"][0]["selected"], "ball-5.5")
        self.assertEqual(report["pose"]["angles_deg"], request)
        self.assertEqual(self.solve(plan=plan)[1]["pose"], report["pose"])
        with self.assertRaisesRegex(ValueError, "axis X"):
            self.solve({"required": {"head": "swivel"}}, request)
        with self.assertRaisesRegex(ValueError, "unknown pose target"):
            self.solve(cfg, {"absent": {"X": 1}})

    def test_full_path_rejection_backtracks_and_records_reason(self):
        # Prefer a real collision fixture for geometry tests (see test_motion). Here the
        # deliberate first failure isolates search behavior from the collision engine.
        calls = []

        def first_fails(a, candidate, angles):
            calls.append(candidate["motion"][0]["type"])
            if len(calls) == 1:
                raise ValueError("pose collision at step 2")
            return check_pose(a, candidate, angles)

        with patch("adaptive_planner.check_pose", side_effect=first_fails):
            _, report = self.solve(BALL, {"head": {"Z": 15}})
        self.assertEqual(calls, ["ball", "ball"])
        self.assertIn("pose collision", report["selection"]["backtracks"][0]["reason"])

    def test_mass_of_fully_cut_descendants_decides(self):
        cfg = dict(required={"head": "ball", "hat": "ball"},
                   holding_nmm={"head": {"ball-6": 2.0, "ball-5.5": 2.0}})
        plan, report = self.solve(cfg, two=True)
        decision = report["selection"]["decisions"][0]
        candidate = next(c for c in decision["candidates"] if c["id"] == decision["selected"])
        self.assertGreater(candidate["gravity_nmm"]*1.2, 2.0)
        self.assertLess(report["holding_gate"]["joints"]["head"]["required_nmm"], 2.0)
        self.assertEqual(report["holding_gate"]["joints"]["head"]["reason"], "unbound_legacy_value")
        self.assertLess(candidate["metrics"]["load"], 100)
        plan["holding_nmm"]["head"] = 0
        _, replay = self.solve(plan=plan, two=True)
        self.assertEqual(replay["holding_gate"]["status"], "fail")
        self.assertEqual(replay["motion"][0]["holding"]["ratio"], 0.)

    def test_oversize_temporary_stock_can_fit_after_second_cut(self):
        solid = md.Manifold.cube([14, 14, 80], center=True)
        cuts = [dict(CUT, origin_mm=[0, 0, -20]), dict(CAP, origin_mm=[0, 0, 10])]
        fixed = self.save("baseline.json", dict(version=1, cuts=cuts))
        prefs = self.save("prefs.json", dict(required={"head": "fixed", "hat": "fixed"}))
        _, plan, report = prepare(solid, "f"*64, [34, 34, 40], None, (), 1.2, False, False, 5, None,
                                  adaptive=True, preferences=prefs, baseline=fixed)
        first = report["selection"]["decisions"][0]["candidates"][0]
        self.assertEqual(first["deferred_bed_fit"], ["head"])
        self.assertEqual(len(plan["print_rotations_deg"]), 3)

    def test_failed_round_trip_backtracks_without_leaking_artifacts(self):
        source = self.root / "block.stl"
        tm.creation.box([14, 14, 44]).export(source)
        baseline = self.save("baseline.json", dict(version=1, cuts=[CUT]))
        prefs = self.save("prefs.json", BALL)
        output = self.root / "kit"
        actual = split_for_print.export
        attempts = []

        def fail_first(assembly, plan, directory, *args, **kwargs):
            attempts.append(plan["cuts"][0]["joints"][0]["options"]["diameter_mm"])
            if len(attempts) == 1:
                (directory/"broken.stl").touch()
                raise ValueError("failed STL round trip")
            return actual(assembly, plan, directory, *args, **kwargs)

        with patch("split_for_print.export", side_effect=fail_first):
            report = split_for_print.run(source, None, output, adaptive=True, step=5,
                                         preferences=prefs, baseline=baseline)
        self.assertEqual(len(set(attempts)), 2)
        self.assertEqual(len(attempts), 2)
        self.assertFalse((output/"broken.stl").exists())
        self.assertEqual(report["reassembly"]["pairs"], 1)
        plan = json.loads((output/"plan.json").read_text())
        self.assertEqual(plan["step_deg"], 5)
        self.assertEqual(plan["cuts"][0]["joints"][0]["options"]["diameter_mm"], attempts[-1])
        decision = json.loads((output/"selection.json").read_text())
        self.assertIn("failed STL round trip", decision["backtracks"][0]["reason"])

    def test_exhausted_is_not_no_solution(self):
        with self.assertRaisesRegex(SearchExhausted, "feasibility unknown"):
            self.solve(dict(BALL, search_budget=1), two=True)
        for bad in [0, -1, True, 1.1]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "search_budget"):
                settings(path=self.save("bad.json", {"search_budget": bad}))

    def bound(self):
        plan, report = self.solve(BALL)
        gate = report["holding_gate"]
        self.assertEqual(gate["status"], "pending")
        entry = gate["joints"]["head"]
        evidence = measurement_template(gate)["holding_evidence"]
        sample = evidence["head"][entry["candidate"]]
        sample.update(measured_nmm=2., cycles=25, sample_id="synthetic-test")
        return plan, evidence, sample

    def test_bound_measurement_same_gate_in_replay_and_adaptive(self):
        plan, evidence, sample = self.bound()
        plan.update(holding_evidence=evidence)
        _, replay = self.solve(plan=plan)
        _, automatic = self.solve(dict(BALL, holding_evidence=evidence))
        self.assertEqual(automatic["holding_gate"], replay["holding_gate"])
        self.assertEqual(replay["holding_gate"]["status"], "pass")
        self.assertEqual(replay["motion"][0]["holding"]["measured_nmm"], 2.)
        sample["measured_nmm"] = 0.01
        self.assertEqual(self.solve(plan=plan)[1]["holding_gate"]["status"], "fail")
        _, automatic = self.solve(dict(BALL, holding_evidence=evidence))
        self.assertEqual(automatic["holding_gate"]["status"], "pending")
        self.assertIn("below margin", automatic["selection"]["backtracks"][0]["reason"])

    def test_stale_measurement_never_qualifies(self):
        plan, evidence, _ = self.bound()
        plan.update(holding_evidence=evidence)
        changes = [
            lambda p: p["cuts"][0]["joints"][0]["options"].update(radial_clearance_mm=.35),
            lambda p: p["print_rotations_deg"].update(body=[15., 0., 0.]),
            lambda p: p.update(material="PETG"),
            lambda p: p.update(nozzle_mm=.2),
            lambda p: p["process"].update(profile_sha256="b"*64),
            lambda p: p["process"].update(layer_height_mm=.16),
            lambda p: p["process"].update(material_lot="different"),
            lambda p: p["process"].update(postprocess="sanded"),
            lambda p: p["process"].update(printer="other"),
        ]
        for i, change in enumerate(changes):
            with self.subTest(i=i):
                variant = deepcopy(plan)
                change(variant)
                _, review = self.solve(plan=variant)
                gate = review["holding_gate"]
                self.assertEqual(gate["status"], "pending")
                self.assertEqual(gate["joints"]["head"]["reason"], "stale_fingerprint")
                self.assertIsNone(review["motion"][0]["holding"]["measured_nmm"])

    def test_incomplete_process_and_legacy_values_cannot_qualify(self):
        plan, report = self.solve(dict(required={"head": "ball"}))
        gate = report["holding_gate"]
        plan.update(measurement_template(gate))
        item = next(iter(plan["holding_evidence"]["head"].values()))
        item.update(sample_id="synthetic", cycles=0, measured_nmm=1)
        _, replay = self.solve(plan=plan)
        status = replay["holding_gate"]["joints"]["head"]
        self.assertEqual(status["reason"], "missing_process_metadata")
        self.assertEqual(status["status"], "pending")
        plan.update(holding_nmm={"head": 0})
        with self.assertRaisesRegex(ValueError, "not both"):
            self.solve(plan=plan)

    def test_fixed_needs_no_holding_measurement(self):
        plan, report = self.solve(dict(required={"head": "fixed"}))
        self.assertEqual(report["holding_gate"]["status"], "not_applicable")
        self.assertEqual(report["holding_gate"]["joints"], {})
        for value in (None, {"missing": [0]*3}, {"head": [0]}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "print"):
                self.solve(plan=dict(plan, print_rotations_deg=value))


if __name__ == "__main__":
    unittest.main()
