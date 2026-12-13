"""Planner regressions with generated shapes only. No character assets or network access."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import manifold3d as md
import numpy as np
import trimesh as tm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from assembly_geometry import Assembly, build
from assembly_landmarks import scan
from assembly_orientation import recommend
from assembly_planner import propose
from split_for_print import reassemble, run

BED = [256]*3
Solid = md.Manifold


def lathe(profile):
    return md.CrossSection([np.array([(0, profile[0][1]), *profile, (0, profile[-1][1])])]).revolve(32)


def model(waist=100, arm=False):
    body = lathe([(12, 73), (19, 84), (12, waist), (21, 125), (7, 144), (15, 160), (10, 180)])
    legs = lathe([(8, 0), (9, 30), (6, 49), (10, 68), (10, 84)])
    for x in (-11, 11):
        body += legs.translate([x, 0, 0])
    if arm:
        arm_mesh = lathe([(9, 13), (7, 24), (4.8, 40), (6.5, 47), (5, 53)])
        body += arm_mesh.rotate((0, 90, 0)).translate((0, 0, 125))
    return body


class LandmarkTests(unittest.TestCase):
    def test_landmarks_follow_shape_and_translation(self):
        for z in (93, 109):
            with self.subTest(waist=z):
                s = model(z).translate([57, -35, 18])
                hits = scan(s)
                self.assertAlmostEqual(hits["waist"][0].section.center[2], z+18, delta=1.5)
                self.assertAlmostEqual(hits["neck"][0].section.center[2], 162, delta=2)
                self.assertGreater(hits["neck"][0].lip, .5)

    def test_refuse_non_figure_and_excessive_wall(self):
        for block in [Solid.cube([40, 20, 180]), Solid.cylinder(180, 25)]:
            with self.assertRaisesRegex(ValueError, "silhouette"):
                propose(block, BED)
        with self.assertRaisesRegex(ValueError, "no reliable"):
            propose(model(), BED, wall=20, regions=["neck"])
        with self.assertRaisesRegex(ValueError, "unknown|invalid"):
            propose(model(), BED, regions=["feet"])

    def test_reject_accidental_second_interface(self):
        # Two posts are connected both above and below the cut. The cap is
        # connected but a second unrelated contour would be sliced as well.
        post = Solid.cube([16, 16, 40], center=True)
        bridge = Solid.cube([48, 16, 4], center=True)
        solid = (post.translate([-16, 0, 0]) + post.translate([16, 0, 0])
                 + bridge.translate([0, 0, -18]) + bridge.translate([0, 0, 18]))
        a = Assembly({"body": solid})
        cut = dict(parent="body", child="cap", origin_mm=[-16, 0, 0], normal=[0, 0, 1],
                   joints=[dict(type="d_peg", diameter_mm=4, depth_mm=4)])
        with self.assertRaisesRegex(ValueError, "additional contours"):
            a.split(cut, 1.2, expected_area=256)

    def test_plan_replays_and_keeps_unchanged_input(self):
        source = model()
        vol = source.volume()
        a, p, report = propose(source, BED)
        self.assertEqual([c["child"] for c in p["cuts"]], ["torso", "head"])
        self.assertEqual([j["type"] for j in p["cuts"][0]["joints"]], ["dowel"]*2)
        self.assertEqual(p["cuts"][1]["joints"][0]["type"], "d_peg")
        self.assertEqual(len(report["skipped"]), 2)
        again = build(source, json.loads(json.dumps(p)))
        self.assertEqual(set(a.parts), set(again.parts))
        self.assertEqual(vol, source.volume())
        for name in a.parts:
            self.assertAlmostEqual(a.parts[name].volume(), again.parts[name].volume())
            self.assertGreater(report["orientations"][name]["selected"]["bed_contact_mm2"], 0)

    def test_sleeve_may_use_magnets_without_changing_waist(self):
        for magnetic, kind in [(False, "d_peg"), (True, "magnet")]:
            with self.subTest(magnetic=magnetic):
                a, p, r = propose(model(arm=True), BED, regions=["wrists"], magnetic=magnetic)
                self.assertEqual(len(a.cuts), 1)
                self.assertEqual(p["cuts"][0]["joints"][0]["type"], kind)
                self.assertEqual(r["skipped"][0]["landmark"], "wrist_neg_x")
                self.assertEqual(a.cuts[0]["child"], "hand_pos_x")

    def test_knees_are_opt_in(self):
        a, p, r = propose(model(), BED, regions=["knees"])
        self.assertEqual(set(a.parts), {"body", "shin_neg_x", "shin_pos_x"})
        self.assertEqual(len(p["cuts"]), 2)
        self.assertFalse(r["skipped"])
        self.assertGreaterEqual(a.cuts[0]["other_caps_preserved"], 1)
        self.assertLess(a.parts["shin_neg_x"].bounding_box()[3], 0)
        self.assertGreater(a.parts["shin_pos_x"].bounding_box()[0], 0)
        self.assertAlmostEqual(a.parts["shin_neg_x"].volume(), a.parts["shin_pos_x"].volume())
        # The second plane coincides with the first. Both integral pegs must survive it.
        for x in (-11, 11):
            witness = Solid.cube([1, 1, 2], center=True).translate((x, 0, 47))
            self.assertAlmostEqual((witness - a.parts["body"]).volume(), 0)

    def test_fit_before_orientation_cost(self):
        slab = Solid.cube([80, 41, 10], center=True)
        assembly = Assembly({"body": slab})
        angles, report = recommend(assembly, [60, 100, 15])
        selected = report["body"]["selected"]
        self.assertTrue(selected["center_supported"])
        self.assertAlmostEqual(selected["bed_contact_mm2"], 3280)
        self.assertAlmostEqual(abs(angles["body"][2]), 90)
        with self.assertRaisesRegex(ValueError, "bed"):
            recommend(assembly, [30, 30, 30])


class AutoExportTests(unittest.TestCase):
    def test_preview_only_then_replay_on_same_mesh(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            buf = model().to_mesh()
            path = root / "model.stl"
            tm.Trimesh(buf.vert_properties, buf.tri_verts).export(path)
            preview = root / "review"
            result = run(path, None, preview, auto=True, preview=True)
            self.assertEqual(result["planner_version"], "2.0")
            self.assertEqual({p.name for p in preview.iterdir()},
                             {"auto_report.json", "auto_review.md", "plan.json", "auto_preview.png"})
            out = root / "parts"
            replay = run(path, preview / "plan.json", out)
            self.assertEqual(replay["source_sha256"], result["source_sha256"])
            self.assertEqual(set(replay["parts"]), set(result["orientations"]))
            full = run(path, None, root / "auto", auto=True)
            self.assertEqual(full["parts"], replay["parts"])
            self.assertEqual(full["reassembly"]["pairs"], 10)
            self.assertLess(full["reassembly"]["max_overlap_mm3"], .001)
            for name, data in full["parts"].items():
                selected = result["orientations"][name]["selected"]
                self.assertAlmostEqual(data["bed_contact_mm2"], selected["bed_contact_mm2"], delta=.01)
            self.assertTrue((root / "auto/plate_01.3mf").exists())

    def test_round_trip_catches_overlap_with_correct_outer_bounds(self):
        original = Solid.cube([10, 10, 10], center=True)
        meshes = {str(i): tm.creation.box(extents=[6, 10, 10]).apply_translation([i*2, 0, 0])
                  for i in (-1, 1)}
        parts = {n: {"model_to_stl": np.eye(4)} for n in meshes}
        with self.assertRaisesRegex(ValueError, "overlap"):
            reassemble(meshes, parts, original)

    def test_auto_failures_are_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            src, dest = Path(d) / "bad.stl", Path(d) / "kit"
            tm.creation.box(extents=[40, 40, 160]).export(src)
            with self.assertRaisesRegex(ValueError, "silhouette"):
                run(src, None, dest, auto=True)
            self.assertFalse(dest.exists())
            dest.mkdir()
            with self.assertRaisesRegex(ValueError, "already exists"):
                run(src, None, dest, auto=True)


if __name__ == "__main__":
    unittest.main()
