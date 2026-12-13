"""Local mortise and clevis for an adjustable through-bolted M2 hinge.

All construction is in the cut frame. +X is the screw insertion direction,
+Z points from the proximal part to the distal part. A positive rotation
around X swings the distal part toward -Y, where the backs are bevelled.
"""
from __future__ import annotations

import numpy as np

from assembly_geometry import EPS, SEGMENTS, Solid, check_part, keys, positive, require, volume


def _box(x0, x1, y0, y1, z0, z1):
    return Solid.cube((x1-x0, y1-y0, z1-z0)).translate((x0, y0, z0))


def _barrel(x0, x1, radius):
    return (Solid.cylinder(x1-x0, radius, circular_segments=SEGMENTS)
            .rotate((0, 90, 0)).translate((x0, 0, 0)))


def _ring(x0, x1, outer, inner):
    return _barrel(x0, x1, outer) - _barrel(x0-.1, x1+.1, inner)


def hardware_solids(frame, info):
    """World-space occupied volumes, without threads, tool sockets or fit deformation."""
    half = info["fork_width_mm"]/2
    mid = info["tongue_mm"]/2
    gap = info["side_gap_mm"]
    start = -half - info["washer_thickness_mm"]
    end = start + info["screw_length_mm"]
    screw = (_barrel(start, end, info["screw_diameter_mm"]/2)
             + _barrel(start-info["head_height_mm"], start, info["head_diameter_mm"]/2))
    # Conservative circumscribed nut barrel. The bore accounts for the
    # engaging thread so it doesn't count as interference with the shank.
    objects = {
        "screw": screw,
        "nut": _ring(-start, -start+info["nut_height_mm"], info["nut_diameter_mm"]/2, 1.025),
        "washer_neg": _ring(start, -half, info["washer_diameter_mm"]/2, 1.10),
        "washer_pos": _ring(half, -start, info["washer_diameter_mm"]/2, 1.10),
        "shim_neg": _ring(-mid-gap, -mid, info["shim_diameter_mm"]/2, 1.10),
        "shim_pos": _ring(mid, mid+gap, info["shim_diameter_mm"]/2, 1.10),
    }
    return {name: piece.transform(np.asarray(frame)[:3]) for name, piece in objects.items()}


def _relieve(stock, frame, sign, radius):
    """Remove just the slice connected to this pivot; leave other limbs alone."""
    reach = 16.
    setback = radius+.40
    # Two 45-degree back bevels leave room for positive flexion. The
    # anterior lip stays close to the original sculpt at the neutral pose.
    band = _box(-reach, reach, -reach, reach, -.1, .5)
    pocket = _box(-reach, reach, -reach, radius+.42, -.1, setback)
    rear = _box(-reach, reach, -reach, 0, -.1, reach).trim_by_plane((0, -1, -1), -.36)
    cutter = band + pocket + rear
    if sign < 0:
        cutter = cutter.mirror((0, 0, 1))
    cut, retained = stock.split(cutter.transform(frame[:3]))
    marker = Solid.sphere(.5, 12).translate(frame[:3, 3])
    patches = cut.decompose()
    selected = [i for i, patch in enumerate(patches) if volume(marker ^ patch) > EPS]
    require(len(selected) == 1, "hinge: ambiguous or missing local cut surface")
    removed = patches.pop(selected[0])
    bounds = removed.transform(np.linalg.inv(frame)[:3]).bounding_box()
    require(max(abs(np.array(bounds))) < reach-.01,
            "hinge: section exceeds local relief envelope, move the cut")
    for patch in patches:
        retained += patch
    return retained


def make_hinge(parent, child, frame, options):
    """Return the two modified world-space solids and a JSON-ready M2 specification."""
    frame = np.asarray(frame, dtype=float)
    require(frame.shape == (4, 4) and np.isfinite(frame).all()
            and np.allclose(frame[3], [0, 0, 0, 1])
            and np.allclose(frame[:3, :3].T @ frame[:3, :3], np.eye(3), atol=1e-7)
            and np.linalg.det(frame[:3, :3]) > 0, "hinge: expected a rigid right-handed frame")
    keys(options, [], ["bore_mm", "side_gap_mm", "min_wall_mm"])
    bore = positive(options.get("bore_mm", 2.4), "bore_mm")
    gap = positive(options.get("side_gap_mm", .25), "side_gap_mm")
    wall = positive(options.get("min_wall_mm", 1.2), "min_wall_mm")
    require(2.2 <= bore <= 2.6, "hinge: use a 2.2–2.6 mm M2 clearance bore")
    require(.15 <= gap <= .35, "hinge: side gap must be between 0.15 and 0.35 mm")
    half, mid, radius = 4.15, 1.6, 3.3
    cheek = mid+gap
    require(wall <= min(half-cheek, radius*np.cos(np.pi/SEGMENTS)-bore/2, 1.6),
            "hinge: inadequate wall for M2 ears")
    edges = [(-half, -cheek), (cheek, half)]
    # Each root must bridge a load-bearing patch inside the original
    # material. The outer corners may follow the limb's curved contour.
    for stock, intervals, sign in ((parent, edges, -1), (child, [(-mid, mid)], 1)):
        for lo, hi in intervals:
            anchor = _box(lo+.20, hi-.20, -1.65, 1.65, radius+.40, radius+2.)
            if sign < 0:
                anchor = anchor.mirror((0, 0, 1))
            require(volume(anchor.transform(frame[:3]) - stock) <= EPS,
                    "hinge: insufficient stock at clevis or tongue root")
    # The pivot itself must sit inside the intended cut, not in an
    # unrelated thin outcrop whose roots happen to be wider than it.
    hub = Solid.cylinder(1., half, circular_segments=SEGMENTS)
    for stock, sign in ((parent, -1), (child, 1)):
        stock_test = hub.translate((0, 0, min(sign, 0)))
        require(volume(stock_test.transform(frame[:3]) - stock) <= EPS,
                "hinge: insufficient material around the pivot")
    parent = _relieve(parent, frame, -1, radius)
    child = _relieve(child, frame, 1, radius)

    def lug(x0, x1, direction):
        stem = _box(x0, x1, -radius, radius, 0, radius+1.6)
        if direction < 0:
            stem = stem.mirror((0, 0, 1))
        return (_barrel(x0, x1, radius) + stem).transform(frame[:3])

    for lo, hi in edges:
        parent += lug(lo, hi, -1)
    child += lug(-mid, mid, 1)
    hole = _barrel(-half-.1, half+.1, bore/2).transform(frame[:3])
    parent -= hole
    child -= hole
    check_part(parent, "hinge clevis")
    check_part(child, "hinge tongue")
    require(volume(parent ^ child) <= EPS, "hinge: neutral interference")
    info = dict(
        type="hinge", center_mm=frame[:3, 3].tolist(), axis=frame[:3, 0].tolist(),
        diameter_mm=bore, depth_mm=2*half, bore_mm=bore, fork_width_mm=2*half,
        ear_diameter_mm=2*radius, ear_thickness_mm=half-cheek, tongue_mm=2*mid, side_gap_mm=gap,
        screw_diameter_mm=2., screw_length_mm=12., head_height_mm=2., head_diameter_mm=4.,
        nut_height_mm=2.5, nut_diameter_mm=4.8, washer_thickness_mm=.3,
        washer_diameter_mm=5., shim_diameter_mm=5., insertion_axis=frame[:3, 0].tolist(),
        hardware=(f"M2×12 mm 内六角圆柱头螺钉 ×1、M2 防松螺母 ×1（高 ≤2.5 mm）、"
                  f"外平垫 Ø5×0.3 mm ×2、舌片摩擦垫 Ø5×{gap:g} mm ×2，垫片内径 2.2 mm。"),
        assembly_note=("舌片两侧各贴一片摩擦垫，滑入叉耳并对孔。螺钉先套外平垫，"
                       "沿局部 −X 到 +X 穿入，另一侧加外平垫和防松螺母。"
                       "逐步调紧到能保持姿态且仍可转动。卡紧时先检查垫片和孔口，勿硬掰。"),
    )
    for name, item in hardware_solids(frame, info).items():
        require(volume(item ^ parent) <= EPS and volume(item ^ child) <= EPS,
                f"hinge: {name} obstructed by adjacent stock")
    return parent, child, info
