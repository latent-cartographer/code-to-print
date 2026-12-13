"""V4 inspection sheets on a real split-shaft coupon and a fixed alternative."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from matplotlib.figure import Figure
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from adaptive_report import render_selection
from adaptive_scoring import settings
from articulated_build import build_motion, coupon
from articulated_motion import analyze, check_pose
from articulated_preview import render
from assembly_geometry import Solid


def fixture(fixed=False):
    size, plan = coupon("swivel")
    if fixed:
        plan["cuts"][0]["joints"] = [dict(type="d_peg", diameter_mm=3, depth_mm=4)]
    assembly, _, _ = build_motion(Solid.cube(size, center=True), plan, [256]*3)
    report = analyze(assembly, step=5, allow_fixed=True)
    angles = {} if fixed else {"tip": {"Z": 10}}
    report.update(version=4, pose=check_pose(assembly, report, angles))
    cfg = settings()
    scores = dict(zip(cfg["weights"], [100, 80, 65, 90, 70, 88]))
    moving = dict(id="swivel-5", status="ok", type="swivel", score=83.125, metrics=scores,
                  gravity_nmm=1.25, measured_nmm=3.5, ranges_deg={"Z": [-90, 90]}, diameter_mm=5.)
    candidates = [
        dict(id="ball-8", type="ball", status="rejected", reason="insufficient socket wall"),
        dict(moving, id="fixed", type="d_peg", diameter_mm=3., score=65., ranges_deg={},
             measured_nmm=None, metrics=dict(scores, motion=0)),
        dict(moving, id="swivel-4", diameter_mm=4, score=83.125, measured_nmm=None),
        dict(moving, id="swivel-7", diameter_mm=7, score=89.75, status="rejected",
             reason="incompatible downstream: blocked cut"),
        moving,
        dict(moving, id="swivel-6", diameter_mm=6, score=67.75),
    ]
    chosen = "fixed" if fixed else "swivel-5"
    decision = dict(child="tip", candidates=candidates, selected=chosen)
    report["selection"] = dict(cfg, step_deg=5, decisions=[decision],
                               skipped=[dict(landmark="wrist_neg_x", reasons=["too narrow"])])
    return assembly, report


class AdaptiveReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def check_png(self, name):
        with Image.open(self.out / name) as image:
            self.assertGreater(image.width, image.height)
            self.assertGreater(image.height, 1000)
            image.verify()

    def test_selection_preserves_tie_choice_and_all_candidates(self):
        assembly, report = fixture()
        original = deepcopy(report)
        render_selection(assembly, report, self.out)
        self.assertEqual(original, report)
        self.check_png("selection.png")
        md = (self.out / "selection.md").read_text(encoding="utf-8")
        self.assertLess(md.index("swivel-5"), md.index("swivel-4"))
        self.assertLess(md.index("swivel-5"), md.index("swivel-7"))
        for item in ("**采用**", "83.125", "swivel-6", "ball-8", "insufficient socket wall",
                     "89.75", "blocked cut", "too narrow", "Z -90° 至 90°", "3.5 N·mm", "未提供",
                     "motion.md", "试印"):
            self.assertIn(item, md)

    def test_swivel_and_fixed_only_sheets_without_cjk_fonts(self):
        for fixed in (False, True):
            with self.subTest(fixed=fixed), patch("articulated_preview.FONTS", ()):
                assembly, report = fixture(fixed)
                texts = []
                save = Figure.savefig

                def capture(fig, *args, **kwargs):
                    texts.extend(t.get_text() for t in fig.texts)
                    save(fig, *args, **kwargs)

                with patch.object(Figure, "savefig", capture):
                    render(assembly, report, self.out)
                self.check_png("motion_preview.png")
                self.check_png("pose_preview.png")
                self.assertTrue(any("MOTION   4.0" in t for t in texts))
                self.assertTrue(any("POSE   4.0" in t for t in texts))
                if fixed:
                    self.assertIn("Fixed joints", texts)
                    self.assertIn("D-peg", texts)
                    self.assertIn("Rear view", texts)
                    self.assertNotIn("Sampled ranges", texts)
                else:
                    self.assertIn("Swivel", texts)
                    self.assertIn("Z", texts)
                    self.assertNotIn("X", texts)

    def test_selection_paginates_custom_sites_without_cjk_fonts(self):
        assembly, report = fixture(fixed=True)
        sites = report["selection"]["decisions"]
        for i in range(8):
            name = f"long_custom_site_number_{i}"
            assembly.parts[name] = assembly.parts["tip"].translate([17*(i+1), 0, 0])
            sites.append(dict(sites[0], child=name))
        with patch("articulated_preview.FONTS", ()):
            render_selection(assembly, report, self.out)
        self.check_png("selection.png")
        self.check_png("selection_02.png")
        self.assertEqual((self.out / "selection.md").read_text(encoding="utf-8").count("**采用**"), 9)


if __name__ == "__main__":
    unittest.main()
