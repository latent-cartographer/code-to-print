"""Single-axis pivot with a split snap head and a captive annular recess (mm)."""
from __future__ import annotations

import math

import manifold3d as md
import numpy as np

from assembly_geometry import EPS, SEGMENTS, Solid, check_part, insertion, keys, positive, require, volume


SECANT = 1/math.cos(math.pi/SEGMENTS)
FACE_GAP = .20
ROOT_LIP = .05


def _cylinder(r, bottom, top):
    return Solid.cylinder(top-bottom, r, circular_segments=SEGMENTS).translate((0, 0, bottom))


def _lathe(profile):
    return md.CrossSection([np.array(profile, dtype=float)]).revolve(SEGMENTS)


def _relieve(parent, child, pose, radius, gap):
    """Lower the bearing face, preserving other limbs crossing the same plane."""
    local = child.transform(np.linalg.inv(pose)[:3])
    marker = md.CrossSection.circle(.05, 12)
    patches = [p for p in local.slice(.001).decompose() if (p ^ marker).area() > 0]
    require(len(patches) == 1, "swivel: missing cut surface at pivot")
    reach = max(np.linalg.norm(p, axis=1).max() for p in patches[0].to_polygons())
    require(reach <= 6*radius, "swivel: cut too broad for local relief")
    size = float(reach+1.)
    removed, rest = parent.split(_cylinder(size, -gap, .01).transform(pose[:3]))
    seed = Solid.sphere(gap/3, 12).translate((0, 0, -gap/2)).transform(pose[:3])
    pieces = removed.decompose()
    near = [i for i, part in enumerate(pieces) if volume(part ^ seed) > EPS]
    require(len(near) == 1, "swivel: ambiguous relief around pivot")
    pieces.pop(near[0])
    for part in pieces:
        rest += part
    return rest, size


class Swivel:
    """Shared dimensions and conservative stock envelopes for planner and builder."""

    def __init__(self, options):
        keys(options, [], ["diameter_mm", "min_wall_mm", "radial_clearance_mm", "retention_mm"])
        self.diameter = positive(options.get("diameter_mm", 5), "diameter_mm")
        self.wall = positive(options.get("min_wall_mm", 1.2), "min_wall_mm")
        self.gap = positive(options.get("radial_clearance_mm", .18), "radial_clearance_mm")
        self.capture = positive(options.get("retention_mm", .12), "retention_mm")
        require((4 <= self.diameter <= 8 or self.diameter in (10,12,14)) and .8 <= self.wall <= 3, "swivel: diameter or wall outside design limits")
        require(.10 <= self.gap <= .35 and .05 <= self.capture <= .18, "swivel: clearance or retention out of range")
        self.bore = self.diameter/2-self.capture
        self.groove = self.diameter/2+self.gap
        self.shaft = self.bore-self.gap
        self.shoulder = 3.+.4*self.diameter
        self.crest = self.shoulder+self.capture+self.gap
        self.tip = self.crest+.40+self.capture+self.gap+.15
        self.depth = self.tip+.30

    def guards(self):
        return (_cylinder((self.shaft+ROOT_LIP+self.wall)*SECANT, -self.wall-FACE_GAP, 0),
                _cylinder((self.groove+self.wall)*SECANT, 0, self.depth+self.wall))


def make_swivel(parent, child, frame, options, *, crown=None):
    """Build and test a snap-in pivot on local +Z. The diameter is the head OD."""
    fit = Swivel(options)
    pose = np.asarray(frame, float)
    require(pose.shape == (4, 4) and np.all(np.isfinite(pose))
            and np.allclose(pose[3], [0, 0, 0, 1])
            and np.allclose(pose[:3, :3].T @ pose[:3, :3], np.eye(3), atol=1e-7)
            and abs(np.linalg.det(pose[:3, :3])-1) < 1e-7, "swivel: invalid rigid frame")
    axis = pose[:3, 2]
    diameter, wall, gap, capture = fit.diameter, fit.wall, fit.gap, fit.capture
    shoulder, crest, tip, depth = fit.shoulder, fit.crest, fit.tip, fit.depth
    r, shaft, bore, groove = diameter/2, fit.shaft, fit.bore, fit.groove
    slot = .75

    def world(solid):
        return solid.transform(pose[:3])

    for guard, stock in zip(fit.guards(), (parent, child)):
        require(volume(world(guard)-stock) <= EPS, "swivel: insufficient socket wall or shaft stock")

    rest, size = _relieve(parent, child, pose, r, FACE_GAP)
    # Split the crown into four independent fingers. On large pivots a central
    # recess limits the thickness of the bending section. Both ramps are 45°.
    inner = max(0., shaft-1.35)
    # Keep the original female ramp while adjusting the free end only.
    female_shoulder, female_crest = shoulder, crest
    land = crest+.40
    if crown is not None:
        r += crown['tip_growth_mm']
        crest -= crown['crest_back_mm']
        land -= crown['tip_growth_mm']
        shoulder = crest-(r-shaft)
        capture = r-bore
        require(bore < r < groove-.035 and land>crest and crest-capture>female_shoulder-FACE_GAP,
                'adjustment would jam or lose the swivel')
    quarter = _lathe([(inner, -.08), (shaft, -.08), (shaft, shoulder), (r, crest),
                      (r, land), (shaft-.15, tip), (inner, tip)])
    quarter = quarter.trim_by_plane((1, 0, 0), slot/2).trim_by_plane((0, 1, 0), slot/2)
    root = _cylinder(shaft+ROOT_LIP, -FACE_GAP-.35, 0)

    def stud(finger):
        crown = Solid.batch_boolean([finger.rotate((0, 0, a)) for a in range(0, 360, 90)], md.OpType.Add)
        return rest + world(root + crown)

    hole = _lathe([(0, -.1), (bore, -.1), (bore, female_shoulder-FACE_GAP),
                   (groove, female_crest-FACE_GAP), (groove, depth), (0, depth)])
    base = stud(quarter)
    cap = child - world(hole)
    check_part(base, "swivel shaft")
    check_part(cap, "swivel socket")
    require(volume(base ^ cap) <= EPS, "swivel: interference at rest")
    # Shift the socket until its narrow bore surrounds the widest section.
    overlap = volume(base ^ cap.translate(axis*(crest-shoulder+.40+FACE_GAP)))
    require(overlap > EPS, "swivel: missing geometric retention")

    # Bound the required motion at the outermost edges of each quarter. At
    # crest height move each side of the slot by shift in X and Y. A linear
    # shear holds the root fixed, retaining the entire head for the path test.
    edge = slot/2
    radial_sum = edge+math.sqrt(r*r-edge*edge)
    target = bore/SECANT-.025
    shift = (radial_sum-math.sqrt(radial_sum**2-2*(r*r-target*target)))/2
    rate = shift/crest
    require(rate*tip < edge-.025, "swivel: insufficient slot travel for insertion")
    compressed = quarter.transform([[1, 0, -rate, 0], [0, 1, -rate, 0], [0, 0, 1, 0]])
    path = insertion([stud(compressed)], cap, axis)
    path.update(mode="snap_fit", flex_model="four fingers sheared inward from fixed root",
                retainer_overlap_mm3=overlap, required_radial_flex_mm=capture,
                max_slot_closure_mm=2*rate*tip, remaining_slot_mm=slot-2*rate*tip,
                physical_flex_verified=False)

    info = dict(type="swivel", center_mm=pose[:3, 3].tolist(), axis=axis.tolist(),
                diameter_mm=diameter, depth_mm=depth, shaft_diameter_mm=2*shaft,
                radial_clearance_mm=gap, socket_diameter_mm=2*groove,
                socket_depth_mm=depth, mouth_diameter_mm=2*bore, min_wall_mm=wall,
                slot_width_mm=slot, finger_count=4, retention_mm=capture,
                face_gap_mm=FACE_GAP, relief_radius_mm=size, insertion=path,
                hardware="", assembly_note="先用韧性材料打印试件。清除十字槽、孔口和内环槽残料。"
                "轴头对准孔口，沿轴线缓慢压入，待四瓣回弹后轻拉确认防脱，再试转。"
                "卡滞、开裂或发白时立即停止。")
    if crown is not None:
        require(path["remaining_slot_mm"]>.24,"swivel: insufficient residual slot width")
        info.update(crest_mm=crest,tip_diameter_mm=2*r,contact_profile=crown)
    return base, cap, info
