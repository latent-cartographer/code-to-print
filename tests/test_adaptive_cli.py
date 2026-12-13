"""V4 selection, constraints and replay on a small synthetic two-piece model."""
from contextlib import redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from split_for_print import main, run


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class AdaptiveCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "block.stl"
        self.baseline = self.root / "fixed.json"
        self.settings = self.root / "preferences.json"
        self.dest = self.root / "kit"
        self.make_block(13)

    def make_block(self, width):
        size = [width, width, 44]
        tm.creation.box(extents=size).export(self.source)
        cut = dict(parent="body", child="head", normal=[0, 0, 1], x_axis=[1, 0, 0],
                   origin_mm=[0., 0., 0.], joints=[dict(type="d_peg", diameter_mm=3, depth_mm=3)])
        plan = dict(version=1, expected_size_mm=size, min_wall_mm=1.2, cuts=[cut])
        self.baseline.write_text(json.dumps(plan), encoding="utf-8")

    def invoke(self, *flags):
        args = ["split_for_print.py", str(self.source), "--out-dir", str(self.dest), *map(str, flags)]
        with patch.object(sys, "argv", args):
            main()

    def select(self, settings, **kwargs):
        self.settings.write_text(json.dumps(settings), encoding="utf-8")
        return run(self.source, None, self.dest, adaptive=True, baseline=self.baseline,
                   preferences=self.settings, step=5, **kwargs)

    def test_preview_ranks_printable_options_and_replays_without_preferences(self):
        self.settings.write_text('{"allow_hardware": false}', encoding="utf-8")
        self.invoke("--adaptive", "--profile", "mobility", "--baseline", self.baseline,
                    "--preferences", self.settings, "--step-deg", 5, "--preview")
        for name in ("selection.json", "selection.md", "selection.png", "pose_preview.png"):
            self.assertGreater((self.dest / name).stat().st_size, 0)
        self.assertFalse(any(p.suffix in (".3mf", ".stl") for p in self.dest.iterdir()))
        record = read(self.dest / "selection.json")
        self.assertEqual(record["profile"], "mobility")
        decision, = record["decisions"]
        self.assertEqual(decision["child"], "head")
        feasible = [c for c in decision["candidates"] if c["status"] == "ok"]
        kinds = {c["type"] for c in feasible}
        self.assertTrue({"ball", "swivel", "d_peg"} <= kinds)
        self.assertFalse({"hinge", "magnet"} & kinds)
        winner, = [c for c in feasible if c["id"] == decision["selected"]]
        self.assertEqual(winner["score"], max(c["score"] for c in feasible))
        self.assertIn(winner["type"], ("ball", "swivel"))
        self.assertEqual(set(winner["metrics"]), set(record["weights"]))
        plan_path = self.dest / "plan.json"
        plan = read(plan_path)
        self.assertEqual(plan["version"], 4)
        self.assertEqual(plan["source_sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(plan["cuts"][0]["joints"][0]["type"], winner["type"])

        # Replaying the resolved plan must not depend on the selection inputs.
        self.settings.unlink()
        self.baseline.unlink()
        full = self.root / "replay"
        run(self.source, plan_path, full)
        preview = read(self.dest / "motion_report.json")
        replay = read(full / "motion_report.json")
        self.assertEqual(preview["motion"], replay["motion"])
        self.assertEqual(replay["motion"][0]["type"], winner["type"])
        self.assertEqual(replay["step_deg"], 5)
        self.assertEqual(read(full / "assembly.json")["version"], 4)
        self.assertEqual(replay["reassembly"]["pairs"], 1)
        self.assertEqual(set(tm.load_scene(full / "plate_01.3mf").geometry), {"head", "body"})

    def test_required_fixed_overrides_mobility_and_exports_printable_kit(self):
        self.select({"required": {"head": "fixed"}}, profile="mobility")
        report = read(self.dest / "motion_report.json")
        self.assertEqual(report["motion"], [])
        self.assertEqual(report["cuts"][0]["joints"][0]["type"], "d_peg")
        self.assertEqual(report["pose"]["angles_deg"], {})
        plate = tm.load_scene(self.dest / "plate_01.3mf")
        self.assertEqual(set(plate.geometry), {"body", "head"})
        self.assertTrue(all(part.is_volume for part in plate.geometry.values()))
        self.assertTrue((self.dest / "pose_preview.png").is_file())

    def test_required_swivel_only_uses_local_z(self):
        self.select({"required": {"head": "swivel"}}, profile="display", preview=True)
        joint, = read(self.dest / "motion_report.json")["motion"]
        self.assertEqual(joint["type"], "swivel")
        axis, = joint["axes"]
        self.assertEqual(axis["label"], "Z")
        self.assertGreater(axis["max_deg"], 0)

    def test_required_ball_cannot_silently_fall_back_on_thin_stock(self):
        self.make_block(7)
        # The very same cut supports the baseline peg, but not a captive ball.
        run(self.source, self.baseline, self.root / "control")
        with self.assertRaises(ValueError):
            self.select({"required": {"head": "ball"}})
        self.assertFalse(self.dest.exists())

    def test_invalid_options_leave_no_output(self):
        self.settings.write_text('{"allow_hardwrae": false}', encoding="utf-8")
        for flags in [("--adaptive", "--profile", "unknown"),
                      ("--adaptive", "--plan", self.baseline),
                      ("--auto", "--baseline", self.baseline),
                      ("--adaptive", "--baseline", self.baseline, "--preferences", self.settings)]:
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exc:
                    self.invoke(*flags)
                self.assertEqual(exc.exception.code, 2)
                self.assertFalse(self.dest.exists())


if __name__ == "__main__":
    unittest.main()
