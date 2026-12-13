"""Regression tests for a four-petal ball socket, using only synthetic solids."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import unittest

import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from articulated_ball import make_ball
from assembly_geometry import EPS, Solid, volume


def coupon(size=13.):
    parent = Solid.cube((size, size, 22), center=True).translate((0, 0, -11))
    return parent, parent.translate((0, 0, 22))


class BallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stud, cls.cap, cls.info = make_ball(*coupon(), np.eye(4), {})

    def test_shape_capture_and_flex_relief(self):
        data = self.info
        json.dumps(data, allow_nan=False)
        self.assertLessEqual(volume(self.stud ^ self.cap), EPS)
        self.assertAlmostEqual(data["mouth_diameter_mm"], data["diameter_mm"]-2*data["retention_mm"])
        self.assertLess(data["radial_clearance_mm"], data["shim_thickness_mm"])
        snap = data["insertion"]
        self.assertGreater(snap["lip_overlap_at_equator_mm3"], .01)
        self.assertLessEqual(snap["max_overlap_mm3"], EPS)
        self.assertGreater(snap["available_radial_relief_mm"], snap["required_radial_flex_mm"])
        self.assertFalse(snap["physical_flex_verified"])
        # Four independent spring fingers and the outer body around them.
        self.assertEqual(len(self.cap.slice(.45).decompose()), 5)
        self.assertEqual(len(self.cap.slice(data["socket_depth_mm"]+.1).decompose()), 1)
        # The seated assembly cannot simply translate past its retention lip.
        self.assertGreater(volume(self.stud ^ self.cap.translate((0, 0, 1.3))), .01)

    def test_swing_and_twist_about_actual_pivot(self):
        pivot = self.info["center_mm"]
        for direction in np.eye(3):
            angle = 45 if direction[2] else 16
            for sign in (-1, 1):
                turn = tm.transformations.rotation_matrix(np.radians(sign*angle), direction, pivot)
                self.assertLessEqual(volume(self.stud ^ self.cap.transform(turn[:3])), EPS)
        extreme = tm.transformations.rotation_matrix(np.radians(40), [1, 0, 0], pivot)
        self.assertGreater(volume(self.stud ^ self.cap.transform(extreme[:3])), EPS)

    def test_off_axis_large_socket_and_stl_roundtrip(self):
        frame = tm.transformations.euler_matrix(.24, -.31, .41)
        frame[:3, 3] = [13, -7, 121]
        p, c = [part.transform(frame[:3]) for part in coupon(18)]
        a, b, info = make_ball(p, c, frame, {"diameter_mm": 10})
        np.testing.assert_allclose(info["center_mm"], frame[:3, 3]+frame[:3, 2]*info["center_offset_mm"])
        np.testing.assert_allclose(info["axis"], frame[:3, 2])
        for s in (a, b):
            m = s.to_mesh()
            exported = tm.Trimesh(m.vert_properties, m.tri_verts, process=False).export(file_type="stl")
            restored = tm.load_mesh(io.BytesIO(exported), file_type="stl")
            self.assertTrue(restored.is_volume)
            self.assertEqual(restored.body_count, 1)
            self.assertAlmostEqual(restored.volume/s.volume(), 1., places=5)

    def test_thin_or_invalid_stock(self):
        for size in (12, 11):
            with self.assertRaisesRegex(ValueError, "stock"):
                make_ball(*coupon(size), np.eye(4), {})
        p, c = coupon()
        with self.assertRaisesRegex(ValueError, "stock"):
            make_ball(p, c.trim_by_plane((0, 0, -1), -5), np.eye(4), {})
        for invalid in ({"diameter_mm": 2}, {"radial_clearance_mm": -.2},
                        {"retention_mm": .31}, {"relief_deg": 0}, {"unknown": True}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                make_ball(p, c, np.eye(4), invalid)
        with self.assertRaisesRegex(ValueError, "frame"):
            make_ball(p, c, np.diag([1, 2, 1, 1]), {})

    def test_local_relief_and_obstructed_path(self):
        p, c = coupon()
        # This other branch actually crosses the relief cylinder, but is distinct.
        bridge = Solid.cube((16, 5, 4), center=True).translate((10, 0, -17))
        upright = Solid.cube((5, 5, 49), center=True).translate((10, 0, 5))
        fixed = p + bridge + upright
        a, _, _ = make_ball(fixed, c, np.eye(4), {})
        self.assertLessEqual(volume(upright - a), EPS)
        # The cap at rest fits, but a rigid overhang blocks the insertion stroke.
        obstacle = Solid.cube((21, 5, 4), center=True).translate((9, 0, 26))
        with self.assertRaisesRegex(ValueError, "collision"):
            make_ball(fixed + obstacle, c, np.eye(4), {})


if __name__ == "__main__":
    unittest.main()
