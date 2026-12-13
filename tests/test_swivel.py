"""Synthetic stock and fitting tests for the V4 captive rotary pivot."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import unittest

import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from adaptive_wrist import wrist_variants
from articulated_swivel import make_swivel
from assembly_geometry import EPS, Solid, frame, local_split, volume


def coupon(size=14.):
    parent = Solid.cube((size, size, 22), center=True).translate((0, 0, -11))
    return parent, parent.translate((0, 0, 22))


class SwivelTests(unittest.TestCase):
    def test_capture_and_rotation(self):
        for diameter in (4, 5, 6, 8):
            with self.subTest(diameter=diameter):
                options = {} if diameter == 5 else {"diameter_mm": diameter}
                a, b, info = make_swivel(*coupon(), np.eye(4), options)
                json.dumps(info, allow_nan=False)
                self.assertEqual(info["diameter_mm"], diameter)
                self.assertAlmostEqual(info["mouth_diameter_mm"], diameter-2*info["retention_mm"])
                self.assertAlmostEqual(info["mouth_diameter_mm"]-info["shaft_diameter_mm"],
                                       2*info["radial_clearance_mm"])
                self.assertEqual(len(a.slice(.5).decompose()), 4)
                self.assertGreater(volume(a ^ b.translate((0, 0, 1))), .1)
                self.assertGreater(volume(a ^ b.rotate((15, 0, 0))), .1)
                for angle in (0, 13.5, -30, 90, 180, 273, 359):
                    self.assertLessEqual(volume(a ^ b.rotate((0, 0, angle))), EPS)
                path = info["insertion"]
                self.assertGreater(path["retainer_overlap_mm3"], .1)
                self.assertLessEqual(path["max_overlap_mm3"], EPS)
                self.assertGreater(path["remaining_slot_mm"], 0)
                self.assertAlmostEqual(path["remaining_slot_mm"]+path["max_slot_closure_mm"],
                                       info["slot_width_mm"])
                self.assertFalse(path["physical_flex_verified"])

    def test_oblique_frame_and_stl_round_trip(self):
        pose = tm.transformations.euler_matrix(.32, -.26, 1.2)
        pose[:3, 3] = [-30, -18, 125]
        p, c = [s.transform(pose[:3]) for s in coupon()]
        a, b, info = make_swivel(p, c, pose, {"diameter_mm": 4, "radial_clearance_mm": .25})
        np.testing.assert_allclose(info["center_mm"], pose[:3, 3])
        np.testing.assert_allclose(info["axis"], pose[:3, 2])
        for s in (a, b):
            m = s.to_mesh()
            exported = tm.Trimesh(m.vert_properties, m.tri_verts, process=False).export(file_type="stl")
            restored = tm.load_mesh(io.BytesIO(exported), file_type="stl")
            self.assertTrue(restored.is_volume)
            self.assertEqual(restored.body_count, 1)
            self.assertAlmostEqual(restored.volume/s.volume(), 1., places=5)

    def test_wall_and_options(self):
        p, c = coupon()
        for thin in ((coupon(6)[0], c), (p, coupon(7.6)[1]),
                     (p, c.trim_by_plane((0, 0, -1), -7.5))):
            with self.assertRaisesRegex(ValueError, "stock"):
                make_swivel(*thin, np.eye(4), {})
        for options in ({"diameter_mm": 3}, {"diameter_mm": 9}, {"retention_mm": 0},
                        {"radial_clearance_mm": .6}, {"min_wall_mm": .1}, {"extra": 42}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                make_swivel(p, c, np.eye(4), options)
        with self.assertRaisesRegex(ValueError, "frame"):
            make_swivel(p, c, np.diag([-1, 1, 1, 1]), {})

    def test_obstruction_and_nearby_stock(self):
        p, c = coupon()
        bridge = Solid.cube((16, 5, 4), center=True).translate((10, 0, -17))
        upright = Solid.cube((5, 5, 49), center=True).translate((10, 0, 5))
        fixed = p + bridge + upright
        a, _, _ = make_swivel(fixed, c, np.eye(4), {})
        self.assertLessEqual(volume(upright-a), EPS)
        overhang = Solid.cube((21, 5, 4), center=True).translate((9, 0, 26))
        with self.assertRaisesRegex(ValueError, "collision"):
            make_swivel(fixed+overhang, c, np.eye(4), {})


class WristTests(unittest.TestCase):
    def setUp(self):
        forearm = Solid.cylinder(22.5, 4.2, circular_segments=48).translate((0, 0, -18))
        palm = Solid.cylinder(11, 3.1, circular_segments=48).translate((0, 0, 4))
        tip = Solid.sphere(5.2, 32).translate((0, 0, 15))
        self.source = forearm + palm + tip
        self.cut = dict(parent="body", child="hand", origin_mm=[0, 0, 0], normal=[0, 0, 1],
                        x_axis=[1, 0, 0], joints=[dict(type="d_peg", diameter_mm=3, depth_mm=3)])
        self.options = dict(diameter_mm=4, radial_clearance_mm=.18)

    def test_move_toward_forearm(self):
        marker = Solid.sphere(.4, 12)
        p, c, _ = local_split(self.source, np.zeros(3), np.eye(3)[2], marker)
        with self.assertRaisesRegex(ValueError, "stock"):
            make_swivel(p, c, np.eye(4), self.options)
        choices = list(wrist_variants(self.source, self.cut, self.options, 1.2))
        self.assertTrue(1 <= len(choices) <= 3)
        for cut in choices:
            pose = np.eye(4)
            pose[:3, :3], pose[:3, 3] = frame(cut), cut["origin_mm"]
            self.assertLess(pose[2, 3], 0)
            base, hand, _ = local_split(self.source, pose[:3, 3], pose[:3, 2], marker.translate(pose[:3, 3]))
            self.assertLessEqual(volume(c-hand), EPS)
            self.assertLessEqual(volume(hand), 1.5*volume(c))
            self.assertEqual(cut["joints"][0]["type"], "swivel")
            make_swivel(base, hand, pose, cut["joints"][0]["options"])
        self.assertEqual(self.cut["origin_mm"], [0, 0, 0])

    def test_reject_double_contour_and_insufficient_stock(self):
        other = Solid.cube((4, 4, 32), center=True).translate((10, 0, 0))
        link = Solid.cube((10, 3, 3), center=True).translate((5, 0, 0))
        linked = self.source + other + link.translate((0, 0, 13)) + link.translate((0, 0, -13))
        self.assertFalse(list(wrist_variants(linked, self.cut, self.options, 1.2)))
        self.assertFalse(list(wrist_variants(self.source, self.cut, {"diameter_mm": 8}, 1.2)))


if __name__ == "__main__":
    unittest.main()
