"""M2 clevis fit, assembly and travel on generated solids only."""
from itertools import combinations
from pathlib import Path
import sys
import unittest

import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from articulated_hinge import hardware_solids, make_hinge
from assembly_geometry import EPS, Solid, insertion, volume


def stock(width=12):
    child, parent = Solid.cube([width, width, 44], center=True).split_by_plane([0, 0, 1], 0)
    return parent, child


class ClevisTests(unittest.TestCase):
    def test_bore_and_friction_stack(self):
        frame = np.eye(4)
        p, c, info = make_hinge(*stock(), frame, {})
        self.assertEqual(info["type"], "hinge")
        self.assertAlmostEqual(info["ear_thickness_mm"]*2 + info["side_gap_mm"]*2
                               + info["tongue_mm"], info["fork_width_mm"])
        hardware = hardware_solids(frame, info)
        self.assertEqual(len(hardware), 6)
        for a, b in combinations([p, c, *hardware.values()], 2):
            self.assertLessEqual(volume(a ^ b), EPS)
        self.assertGreater(hardware["screw"].bounding_box()[3],
                           hardware["nut"].bounding_box()[3])
        for diameter in (2.39, 2.42):
            gauge = Solid.cylinder(10, diameter/2, circular_segments=96, center=True).rotate((0, 90, 0))
            for part in (p, c):
                self.assertEqual(volume(gauge ^ part) > EPS, diameter > 2.4)
        # Tongue and both shims slide in as a stack before the bolt.
        for name in ("shim_neg", "shim_pos"):
            self.assertLessEqual(insertion([p], hardware[name], np.array([0, 0, 1]))["max_overlap_mm3"], EPS)
        self.assertLessEqual(insertion([p], c, np.array([0, 0, 1]))["max_overlap_mm3"], EPS)
        self.assertLessEqual(insertion([p, c], hardware["screw"], np.array([-1, 0, 0]))["max_overlap_mm3"], EPS)

    def test_oblique_world_pose_and_stops(self):
        frame = tm.transformations.euler_matrix(.45, -.35, .26)
        frame[:3, 3] = [28.5, 146, -9.8]
        parent, child = (s.transform(frame[:3]) for s in stock())
        p, c, info = make_hinge(parent, child, frame, dict(side_gap_mm=.2))
        np.testing.assert_allclose(info["axis"], frame[:3, 0])
        np.testing.assert_allclose(info["center_mm"], frame[:3, 3])
        hardware = hardware_solids(frame, info)
        self.assertAlmostEqual(hardware["shim_neg"].min_gap(c, .5), 0)
        for angle in range(0, 91, 5):
            movement = tm.transformations.rotation_matrix(np.radians(angle),
                                                           info["axis"], info["center_mm"])
            moving = c.transform(movement[:3])
            self.assertAlmostEqual(p.min_gap(moving, .5), .2, places=6)
            self.assertLessEqual(volume(moving ^ p), EPS)
            for item in hardware.values():
                self.assertLessEqual(volume(moving ^ item), EPS)
        for angle in (-15, 100):
            movement = tm.transformations.rotation_matrix(np.radians(angle),
                                                           info["axis"], info["center_mm"])
            self.assertGreater(volume(p ^ c.transform(movement[:3])), EPS)

    def test_do_not_cut_adjacent_independent_stock(self):
        # A second limb also enters the local cutter's bounding box. Only the
        # stock joined to this pivot within the relief may be removed.
        parent, child = stock()
        neighbor = Solid.cube([3, 3, 29], center=True).translate([12, 0, -7])
        bridge = Solid.cube([14, 4, 3], center=True).translate([6, 0, -19])
        p, c, _ = make_hinge(parent + bridge + neighbor, child, np.eye(4), {})
        self.assertLessEqual(volume(neighbor-p), EPS)
        self.assertLessEqual(volume(bridge-p), EPS)
        for part in (p, c):
            self.assertEqual(len(part.decompose()), 1)
            raw = part.to_mesh()
            mesh = tm.Trimesh(raw.vert_properties[:, :3], raw.tri_verts)
            self.assertTrue(mesh.is_volume)
            self.assertEqual(mesh.body_count, 1)

    def test_reject_unsafe_or_ambiguous_geometry(self):
        for options in (dict(side_gap_mm=0), dict(bore_mm=2.), dict(min_wall_mm=2.2),
                        dict(side_gap_mm=float("nan")), dict(typo=5)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                make_hinge(*stock(), np.eye(4), options)
        for invalid in (np.diag([-1, 1, 1, 1]), np.eye(3), np.diag([1, 1, 1.2, 1])):
            with self.assertRaisesRegex(ValueError, "frame"):
                make_hinge(*stock(), invalid, {})
        with self.assertRaisesRegex(ValueError, "insufficient"):
            make_hinge(*stock(7), np.eye(4), {})
        with self.assertRaisesRegex(ValueError, "relief envelope"):
            make_hinge(*stock(36), np.eye(4), {})


if __name__ == "__main__":
    unittest.main()
