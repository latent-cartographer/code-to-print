"""End-to-end V3 export and replay on small, reproducible joint coupons."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import trimesh as tm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from articulated_build import coupon
from split_for_print import main, run


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class ArticulatedExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def check_kit(self, out, kind):
        required = {"assembly.json", "assembly.md", "plan.json", "motion_report.json", "motion.md",
                    "pose.glb", "motion_preview.png", "plate_01.3mf", "body.stl", "tip.stl"}
        self.assertFalse(required - {p.name for p in out.iterdir() if p.stat().st_size})
        assembly = read(out / "assembly.json")
        plan = read(out / "plan.json")
        report = read(out / "motion_report.json")
        self.assertEqual(plan["version"], 3)
        self.assertEqual(assembly["version"], 3)
        self.assertEqual(assembly["motion_report"], "motion_report.json")
        self.assertEqual(report["reassembly"], assembly["reassembly"])
        self.assertRegex(plan["source_sha256"], r"^[a-f0-9]{64}$")
        self.assertEqual(plan["source_sha256"], assembly["source_sha256"])
        self.assertEqual(plan["step_deg"], report["step_deg"])
        joint, = report["motion"]
        self.assertEqual(joint["type"], kind)
        self.assertEqual(joint["child"], "tip")
        self.assertGreater(report["samples"], 1)
        self.assertEqual({p.name for p in out.glob("*.stl")}, {"body.stl", "tip.stl"})
        plate = tm.load_scene(out / "plate_01.3mf")
        self.assertEqual(set(plate.geometry), {"body", "tip"})
        self.assertTrue(all(mesh.is_volume for mesh in plate.geometry.values()))
        # Purchased hardware belongs in the assembly view only. Compare the
        # posed GLB to the inverse print transform, including Y-up and metres.
        posed = tm.load_scene(out / "pose.glb")
        transforms = report["pose"]["transforms"]
        self.assertEqual(report["neutral"]["objects"], len(transforms))
        self.assertEqual(set(posed.graph.nodes_geometry), set(transforms))
        self.assertEqual(len(transforms) > 2, kind == "hinge")
        for name in ("body", "tip"):
            mat, key = posed.graph[name]
            actual = posed.geometry[key].copy().apply_transform(mat)
            printed = tm.load_mesh(out / f"{name}.stl")
            self.assertTrue(printed.is_volume)
            self.assertAlmostEqual(printed.bounds[0, 2], 0., places=4)
            inverse = np.linalg.inv(assembly["parts"][name]["model_to_stl"])
            printed.apply_transform(transforms[name] @ inverse)
            xyz = printed.vertices[:, [0, 2, 1]] * [.001, .001, -.001]
            np.testing.assert_allclose(actual.bounds, [xyz.min(0), xyz.max(0)], atol=1e-6)
        return report

    def test_ball_preview_then_replay_with_pose(self):
        review, out = self.root / "review", self.root / "replay"
        run(None, None, review, joint_test="ball", preview=True, step=4)
        self.assertFalse(any(p.suffix in (".stl", ".3mf") or p.name.startswith("assembly.")
                             for p in review.iterdir()))
        self.assertTrue((review / "motion_preview.png").is_file())
        self.assertTrue((review / "pose_preview.png").is_file())
        preview = read(review / "motion_report.json")
        self.assertEqual(preview["step_deg"], 4)
        pose = self.root / "pose.json"
        pose.write_text('{"tip":{"Z":16}}', encoding="utf-8")
        run(None, review / "plan.json", out, joint_test="ball", pose_path=pose)
        full = self.check_kit(out, "ball")
        self.assertEqual(full["step_deg"], 4)
        self.assertEqual(full["pose"]["angles_deg"], read(pose))
        self.assertEqual(full["pose"]["samples"], 5)
        self.assertEqual(full["motion"], preview["motion"])

    def test_hinge_and_waist_kits(self):
        for block, kind in [("hinge", "hinge"), ("waist", "ball")]:
            with self.subTest(block=block):
                out = self.root / block
                run(None, None, out, joint_test=block, step=5)
                self.check_kit(out, kind)
                if block == "waist":
                    joint = read(out / "assembly.json")["cuts"][0]["joints"][0]
                    self.assertEqual(joint["diameter_mm"], 10)

    def test_wrong_source_and_failed_export_leave_no_kit(self):
        plan_path, dest = self.root / "plan.json", self.root / "kit"
        _, plan = coupon("ball")
        plan["source_sha256"] = "0" * 64
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "(?i)source|hash|sha"):
            run(None, plan_path, dest, joint_test="ball")
        self.assertEqual(set(self.root.iterdir()), {plan_path})
        with patch("split_for_print.save_plates", side_effect=OSError("simulated write failure")):
            with self.assertRaisesRegex(OSError, "simulated write failure"):
                run(None, None, dest, joint_test="ball", step=5)
        self.assertEqual(set(self.root.iterdir()), {plan_path})

    def test_conflicting_cli_modes(self):
        dest = self.root / "kit"
        v1 = ROOT / "templates" / "assembly_coupon.json"
        for flags in [("--joint-test", "hinge", "--coupon"), ("--joint-test", "ball", "--auto"),
                      ("--joint-test", "hinge", "--articulate"), ("--auto", "--articulate", "figure.stl"),
                      ("--joint-test", "waist", "--plan", str(v1)), ("--coupon", "--step-deg", "2")]:
            args = ["split_for_print.py", *flags, "--out-dir", str(dest)]
            with self.subTest(flags=flags), patch.object(sys, "argv", args), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exc:
                    main()
                self.assertEqual(exc.exception.code, 2)
                self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()
