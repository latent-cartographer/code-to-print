"""Check V4 coupon identity, print orientation and pairing on the saved plates."""
from contextlib import redirect_stderr
from copy import deepcopy
import io
from itertools import combinations
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from adaptive_fit import export_fit


def cut(name, kind, **options):
    return dict(parent="body", child=name, joints=[dict(type=kind, options=options)])


class AdaptiveFitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.fit = self.out / "fit"

    def check_plates(self, bed, axis):
        seen = set()
        for plate in self.fit.glob("plate_*.3mf"):
            scene = tm.load_scene(plate)
            placed = {}
            for node in scene.graph.nodes_geometry:
                mat, name = scene.graph[node]
                self.assertNotIn(name, seen)
                seen.add(name)
                stl = tm.load_mesh(self.fit / f"{name}.stl")
                self.assertTrue(stl.is_volume)
                self.assertEqual(stl.body_count, 1)
                bottom = stl.triangles[:, :, 2].max(axis=1) < .001
                # The entire uncut flat end should contact the bed.
                area = stl.area_faces[bottom].sum()
                self.assertAlmostEqual(area, np.prod(stl.extents[:2]), places=4)
                mesh = scene.geometry[name].copy().apply_transform(mat)
                self.assertAlmostEqual(mesh.volume, stl.volume, places=4)
                lo, hi = mesh.bounds
                self.assertAlmostEqual(lo[2], 0., places=5)
                self.assertTrue(np.all(lo[:2] >= 8 - 1e-5))
                self.assertTrue(np.all(hi <= np.array(bed) - [8, 8, 0] + 1e-5))
                placed[name] = mesh.bounds
            for a, b in combinations(placed.values(), 2):
                self.assertTrue(np.any(a[1] < b[0]) or np.any(b[1] < a[0]))
            for name, bounds in placed.items():
                prefix, side = name.rsplit("_", 1)
                if side == "body":
                    tip = placed[prefix + "_tip"]
                    self.assertAlmostEqual(tip[0, axis] - bounds[1, axis], 4.)
                    self.assertAlmostEqual(tip[0, 1-axis], bounds[0, 1-axis])
                else:
                    self.assertIn(prefix + "_body", placed)
        self.assertEqual(seen, {path.stem for path in self.fit.glob("*.stl")})
        return seen

    def test_effective_options_and_matching_guide(self):
        plan = dict(version=4, min_wall_mm=1.4, cuts=[
            cut("head", "ball"), cut("arm", "ball", diameter_mm=6., radial_clearance_mm=.18),
            cut("wrist", "ball", radial_clearance_mm=.28), cut("knee", "hinge", bore_mm=2.5),
            cut("torso", "swivel", diameter_mm=8), cut("foot", "peg")])
        original = deepcopy(plan)
        bed = [180, 180, 100]
        export_fit(plan, bed, self.out)
        self.assertEqual(plan, original)
        self.assertEqual(len(list(self.fit.glob("*.3mf"))), 1)
        names = self.check_plates(bed, axis=0)
        self.assertEqual(len(names), 8)
        guide = (self.fit / "fit.md").read_text(encoding="utf-8")
        for text in (*names, "head", "arm", "wrist", "knee", "torso", "Ø8", "Ø2.5",
                     "1.4 mm", "径向间隙 0.28", "M2×12", "plate_01.3mf"):
            self.assertIn(text, guide)
        self.assertNotIn("foot", guide)
        # An increased radial clearance changes the actual socket geometry.
        small, large = sorted(self.fit.glob("*ball_tip.stl"))
        self.assertGreater(tm.load_mesh(small).volume, tm.load_mesh(large).volume)

    def test_narrow_bed_keeps_vertical_pairs_on_separate_plates(self):
        bed = [30, 48, 35]
        plan = dict(version=4, cuts=[cut("head", "ball"), cut("elbow", "hinge"), cut("hand", "swivel")])
        export_fit(plan, bed, self.out)
        self.assertEqual(len(self.check_plates(bed, axis=1)), 6)
        self.assertEqual({p.name for p in self.fit.glob("*.3mf")},
                         {"plate_01.3mf", "plate_02.3mf", "plate_03.3mf"})

    def test_oversize_pair_is_reported_without_losing_smaller_pair_or_kit(self):
        bed = [30, 45, 35]
        plan = dict(version=4, cuts=[cut("neck", "ball"), cut("knee", "hinge")])
        main = self.out / "assembly.md"
        main.write_text("main", encoding="utf-8")
        with redirect_stderr(io.StringIO()) as log:
            export_fit(plan, bed, self.out)
        self.assertEqual(main.read_text(encoding="utf-8"), "main")
        self.assertIn("热床空间不足", log.getvalue())
        self.assertIn("跳过 fit_01_ball", (self.fit / "fit.md").read_text(encoding="utf-8"))
        self.assertEqual(self.check_plates(bed, axis=1), {"fit_02_hinge_body", "fit_02_hinge_tip"})

    def test_thick_wall_small_ball_and_low_z_limit(self):
        plan = dict(version=4, min_wall_mm=3., cuts=[
            cut("head", "ball", diameter_mm=5, radial_clearance_mm=.35)])
        export_fit(plan, [100, 100, 25], self.out)
        self.assertEqual(len(tm.load_scene(self.fit / "plate_01.3mf").geometry), 2)
        short = self.out / "short"
        short.mkdir()
        with redirect_stderr(io.StringIO()) as log:
            export_fit(plan, [100, 100, 12], short)
        self.assertIn("热床空间不足", log.getvalue())
        self.assertEqual({p.name for p in (short / "fit").iterdir()}, {"fit.md"})

    def test_fixed_kit_has_no_coupons(self):
        plan = dict(version=4, cuts=[cut("torso", "dowel"), cut("hand", "magnet")])
        export_fit(plan, [256] * 3, self.out)
        self.assertFalse(self.fit.exists())


if __name__ == "__main__":
    unittest.main()
