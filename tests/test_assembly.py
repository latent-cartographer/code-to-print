"""Run with python -m unittest discover -s tests. No customer mesh required."""
from __future__ import annotations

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

from assembly_geometry import build, insertion, volume
from split_for_print import pack, run

BOX = md.Manifold.cube([40, 30, 40], center=True)
COUPON = ROOT / "templates/assembly_coupon.json"


def plan(kind="d_peg", **kwargs):
    joint = dict(type=kind, diameter_mm=6, depth_mm=6, **kwargs)
    return dict(version=1, cuts=[dict(parent="body", child="cap", origin_mm=[0, 0, 0],
                                     normal=[0, 0, 1], joints=[joint])])


class GeometryTests(unittest.TestCase):
    def test_keying_and_radial_clearance(self):
        for kind in ["peg", "d_peg"]:
            a = build(BOX, plan(kind))
            body, cap = a.parts["body"], a.parts["cap"]
            self.assertAlmostEqual(volume(body ^ cap), 0)
            self.assertAlmostEqual(volume(body ^ cap.translate([0.19, 0, 0])), 0)
            self.assertGreater(volume(body ^ cap.translate([0.25, 0, 0])), 0.001)
            turned = volume(body ^ cap.rotate([0, 0, 90]))
            self.assertEqual(turned > 1.0, kind == "d_peg")

    def test_magnet_pockets_on_both_sides(self):
        a = build(BOX, plan("magnet", radial_clearance_mm=0.15))
        j = a.cuts[0]["joints"][0]
        self.assertEqual(j["magnets_required"], 2)
        self.assertEqual(len(a.parts), 2)
        pocket = md.Manifold.cylinder(6.1, 3.15, circular_segments=96)
        for solid in a.parts.values():
            self.assertAlmostEqual(volume(solid), volume(BOX)/2 - volume(pocket), places=5)

    def test_reversed_peg_slanted_plane(self):
        p = plan("peg", peg_on="child")
        p["cuts"][0]["normal"] = [1, 0, 2]
        a = build(BOX, p)
        self.assertGreater(volume(a.parts["cap"]), volume(BOX)/2)
        self.assertLess(volume(a.parts["body"]), volume(BOX)/2)
        self.assertLess(a.cuts[0]["insertion"]["max_overlap_mm3"], 1e-5)

    def test_other_tower_is_preserved(self):
        base = md.Manifold.cube([50, 24, 15], center=True).translate((0, 0, -10))
        tower = md.Manifold.cube([16, 16, 25], center=True)
        source = base + tower.translate((-12, 0, 0)) + tower.translate((12, 0, 0))
        p = plan()
        p["cuts"][0]["origin_mm"] = [-12, 0, 0]
        a = build(source, p)
        self.assertEqual(a.cuts[0]["other_caps_preserved"], 1)
        self.assertLess(a.parts["cap"].bounding_box()[3], 0)
        untouched = tower.translate((12, 0, 0))
        self.assertAlmostEqual(volume(untouched - a.parts["body"]), 0)
        self.assertLess(a.cuts[0]["split_error_mm3"], 1e-6)

    def test_nested_cuts_and_reserved_wall(self):
        p = plan()
        cut = dict(plan("dowel")["cuts"][0], parent="cap", child="tip", origin_mm=[10, 0, 11])
        p["cuts"].append(cut)
        a = build(BOX, p)
        self.assertEqual(set(a.parts), {"body", "cap", "tip", "pin_02_01"})
        cut["origin_mm"][2] = 5
        with self.assertRaisesRegex(ValueError, "previous joint"):
            build(BOX, p)

    def test_insertion_can_fail_away_from_seated_position(self):
        moving = md.Manifold.cube([3, 3, 3], center=True)
        fixed = moving.translate([0, 0, 10])
        self.assertAlmostEqual(volume(fixed ^ moving), 0)
        with self.assertRaisesRegex(ValueError, "collision"):
            insertion([fixed], moving, np.array([0, 0, 1]))

    def test_insufficient_wall_and_conflicting_holes(self):
        for offset in [[16, 0], [0, 13]]:
            with self.assertRaisesRegex(ValueError, "material"):
                build(BOX, plan(offset_mm=offset))
        p = plan()
        p["cuts"][0]["joints"].append(plan("magnet", offset_mm=[6.5, 0])["cuts"][0]["joints"][0])
        with self.assertRaisesRegex(ValueError, "too close"):
            build(BOX, p)

    def test_invalid_plan(self):
        for override in [dict(normal=[0, 0, 0]), dict(x_axis=[0, 0, 1]),
                         dict(child="../bad"), dict(child="body"), dict(child="pin_01"),
                         dict(parent="missing"), dict(joints=[]), dict(origin_mm=[0, 0, 80]),
                         dict(unused_param=True)]:
            p = plan()
            p["cuts"][0].update(override)
            with self.subTest(override=override), self.assertRaises(ValueError):
                build(BOX, p)
        for invalid in [plan("ball"), plan(radial_clearance_mm=-0.1),
                        plan(axial_clearance_mm=float("nan")), dict(plan(), version=2),
                        dict(plan(), expected_size_mm=[40, 30, 39])]:
            with self.assertRaises(ValueError):
                build(BOX, invalid)


class ExportTests(unittest.TestCase):
    def test_coupon_roundtrip_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "parts"
            result = run(None, COUPON, dest)
            self.assertEqual(len(result["parts"]), 3)
            self.assertTrue((dest / "assembly_01.png").exists())
            self.assertEqual(result["assembly_order"], ["lid"])
            self.assertEqual(len(tm.load_scene(dest / "plate_01.3mf").geometry), 3)
            restored = {}
            for name, data in result["parts"].items():
                mesh = tm.load_mesh(dest / f"{name}.stl")
                self.assertTrue(mesh.is_volume)
                self.assertGreater(data["bed_contact_mm2"], 0)
                self.assertAlmostEqual(mesh.bounds[0, 2], 0, places=5)
                mesh.apply_transform(np.linalg.inv(data["model_to_stl"]))
                restored[name] = mesh
            np.testing.assert_allclose(restored["pin_01_03"].bounds.mean(axis=0), [7, 0, 9], atol=1e-5)
            np.testing.assert_allclose(restored["pin_01_03"].extents, [5, 5, 11], atol=1e-5)
            with self.assertRaisesRegex(ValueError, "already exists"):
                run(None, COUPON, dest)

    def test_failed_output_is_not_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "parts"
            with self.assertRaisesRegex(ValueError, "bed"):
                run(None, COUPON, dest, [45, 45, 100])
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_standalone_keeps_scale_and_world_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            block = tm.creation.box(extents=[40, 30, 40]).apply_translation([7, -4, 35])
            block.export(parent / "input.stl")
            p = plan("dowel")
            p["cuts"][0]["origin_mm"] = [7, -4, 35]
            p["print_rotations_deg"] = {"cap": [180, 0, 0]}
            (parent / "plan.json").write_text(json.dumps(p))
            dest = parent / "kit"
            r = run(parent / "input.stl", parent / "plan.json", dest, [60, 50, 50])
            cap = tm.load_mesh(dest / "cap.stl")
            cap.apply_transform(np.linalg.inv(r["parts"]["cap"]["model_to_stl"]))
            np.testing.assert_allclose(cap.bounds, [[-13, -19, 35], [27, 11, 55]], atol=1e-5)
            self.assertTrue((dest / "plate_02.3mf").is_file())

    def test_plate_clearances(self):
        meshes = {str(i): tm.creation.box(extents=[21+i, 20+i, 5]) for i in range(9)}
        locations = pack(meshes, [100, 100, 100])
        used = []
        for name, (plate, delta) in locations.items():
            lo, hi = (meshes[name].bounds + delta)[:, :2]
            self.assertTrue(np.all(lo >= 8) and np.all(hi <= 92))
            for page, lower, upper in used:
                if plate == page:
                    self.assertTrue(np.any((lo - upper >= 12) | (lower - hi >= 12)))
            used.append((plate, lo, hi))


if __name__ == "__main__":
    unittest.main()
