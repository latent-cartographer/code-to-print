"""Fixed joints in a single, shared millimetre coordinate system."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import manifold3d as md
import numpy as np

Solid = md.Manifold
EPS = 1e-5  # mm³, absolute tolerance for boolean residue
SEGMENTS = 96


def require(condition, message):
    if not condition:
        raise ValueError(message)


def keys(data, required, optional=()):
    require(isinstance(data, dict), "expected a JSON object")
    missing = set(required) - data.keys()
    extra = data.keys() - set(required) - set(optional)
    require(not missing, f"missing {sorted(missing)}")
    require(not extra, f"unknown fields {sorted(extra)}")


def number(val, label):
    require(type(val) in (float, int) and math.isfinite(val), f"invalid {label}")
    return float(val)


def positive(val, label):
    val = number(val, label)
    require(val > 0, f"{label} must be positive")
    return val


def vector(val, size, label):
    require(isinstance(val, list) and len(val) == size, f"expected {size} values in {label}")
    return np.array([number(v, label) for v in val])


def unit(v):
    length = np.linalg.norm(v)
    require(math.isfinite(length) and length > 1e-8, "degenerate axis or parallel x_axis")
    return v / length


def frame(cut):
    z = unit(vector(cut["normal"], 3, "normal"))
    x = vector(cut["x_axis"], 3, "x_axis") if "x_axis" in cut else np.eye(3)[np.argmin(abs(z))]
    y = unit(np.cross(z, x))
    return np.column_stack([np.cross(y, z), y, z])


def volume(solid):
    require(solid.status() == md.Error.NoError, f"geometry failure: {solid.status()}")
    v = solid.volume()
    require(math.isfinite(v) and v >= -EPS, f"invalid volume {v}")
    return max(0.0, v)


def check_part(solid, name):
    require(volume(solid) > EPS, f"{name}: empty part")
    require(len(solid.decompose()) == 1, f"{name}: multiple shells, adjust the cut or repair input")


@dataclass
class Joint:
    kind: str
    center: np.ndarray
    axes: np.ndarray
    radius: float
    depth: float
    radial: float
    axial: float
    wall: float
    peg_on: str

    @classmethod
    def parse(cls, data, origin, axes, wall):
        keys(data, ["type", "diameter_mm", "depth_mm"],
             ["offset_mm", "radial_clearance_mm", "axial_clearance_mm", "peg_on"])
        kind = data["type"]
        require(kind in ("peg", "d_peg", "dowel", "magnet"), f"unknown joint {kind}")
        peg_on = data.get("peg_on", "parent")
        require(peg_on in ("parent", "child"), "peg_on must be parent or child")
        require("peg_on" not in data or kind in ("peg", "d_peg"), "peg_on only for integral pegs")
        offset = vector(data.get("offset_mm", [0, 0]), 2, "offset_mm")
        r = positive(data["diameter_mm"], "diameter_mm") / 2
        h = positive(data["depth_mm"], "depth_mm")
        radial = positive(data.get("radial_clearance_mm", 0.2), "radial_clearance_mm")
        axial = positive(data.get("axial_clearance_mm", 0.1 if kind == "magnet" else 0.4),
                         "axial_clearance_mm")
        require(radial < r and axial < h, "clearance exceeds connector size")
        if kind == "d_peg":
            require(radial < 0.4 * r, "clearance defeats the D key")
        return cls(kind, origin + axes[:, :2] @ offset, axes, r, h, radial, axial, wall, peg_on)

    def shape(self, lo, hi, clearance=0.0, guard=False):
        radius = self.radius + clearance
        if guard:
            # Circumscribe the reserved wall even between polygon vertices.
            radius = (radius + self.wall) / math.cos(math.pi / SEGMENTS)
        shape = Solid.cylinder(hi - lo, radius, circular_segments=SEGMENTS)
        if self.kind == "d_peg" and not guard:
            flat = self.radius * 0.6 + clearance
            shape = shape.trim_by_plane((-1, 0, 0), -flat)
        return shape.transform(np.column_stack([self.axes, self.center + self.axes[:, 2] * lo]))

    def guards(self):
        far = self.depth + self.axial + self.wall
        integral = self.kind in ("peg", "d_peg")
        neg = self.wall if integral and self.peg_on == "parent" else far
        pos = self.wall if integral and self.peg_on == "child" else far
        return (self.shape(-neg, 0, self.radial, True),
                self.shape(0, pos, self.radial, True))

    def protected(self, guards):
        # A later plane must preserve both the root and the protruding peg.
        neg, pos = guards
        if self.kind in ("peg", "d_peg"):
            if self.peg_on == "parent":
                neg = self.shape(-self.wall, self.depth, self.radial, True)
            else:
                pos = self.shape(-self.depth, self.wall, self.radial, True)
        return neg, pos

    def apply(self, parent, child, pin_id):
        h, end = self.depth, self.depth + self.axial
        embed = min(self.wall / 2, 0.5)
        info = dict(type=self.kind, center_mm=self.center.tolist(),
                    diameter_mm=2 * self.radius, depth_mm=h,
                    socket_diameter_mm=2 * (self.radius + self.radial),
                    socket_depth_mm=end, radial_clearance_mm=self.radial,
                    axial_clearance_mm=self.axial)
        pin = None
        if self.kind in ("peg", "d_peg"):
            info["peg_on"] = self.peg_on
            if self.peg_on == "parent":
                parent += self.shape(-embed, h)
                child -= self.shape(-embed, end, self.radial)
            else:
                child += self.shape(-h, embed)
                parent -= self.shape(-end, embed, self.radial)
        else:
            hole = self.shape(-end, end, self.radial)
            parent -= hole
            child -= hole
            if self.kind == "dowel":
                pin = self.shape(-h, h)
                info.update(pin=pin_id, pin_length_mm=2 * h)
            else:
                info["magnets_required"] = 2
        return parent, child, pin, info


def local_split(source, origin, axis, first_guard):
    """Keep only the connected cap under the connector. Rejoin unrelated caps."""
    above, below = source.split_by_plane(axis, float(axis @ origin))
    require(volume(above) > EPS and volume(below) > EPS, "plane misses the part")
    caps = above.decompose()
    selected = [i for i, cap in enumerate(caps) if volume(first_guard ^ cap) > EPS]
    require(len(selected) == 1, "first joint does not select one cut region")
    child = caps.pop(selected[0])
    for other in caps:
        below += other
    # A beard or strand can dip below a neck plane and connect exclusively to the head.
    # Track the one parent touched by the reflected stock probe. Rejoin other shells
    # to the cap only if they form a single closed solid, retaining volume and cut area.
    lower=below.decompose()
    restored=0
    if len(lower)>1:
        probe=first_guard.mirror(axis).translate(axis*float(2*(axis@origin)))
        roots=[i for i,part in enumerate(lower) if volume(part ^ probe)>EPS]
        require(len(roots)==1,'ambiguous stock under plane')
        below=lower.pop(roots[0])
        restored=len(lower)
        child=Solid.batch_boolean([child,*lower],md.OpType.Add)
    check_part(below, "remainder")
    check_part(child, "detached piece")
    delta = abs(volume(source) - volume(below) - volume(child))
    require(delta <= max(EPS, volume(source) * 1e-8), "split changed the source volume")
    return below, child, dict(other_caps_preserved=len(caps), split_error_mm3=delta, dependent_lobes=restored)


def insertion(fixed, moving, axis):
    """Sample from fully seated to clear of all fixed vertices, including nearby limbs."""
    def projection(solid):
        return np.einsum("ij,j->i", solid.to_mesh().vert_properties[:, :3], axis)

    high = max(np.max(projection(s)) for s in fixed)
    low = np.min(projection(moving))
    travel = max(0.0, high - low) + 0.5
    count = max(9, math.ceil(travel / 1.0) + 1)
    worst = 0.0
    for distance in np.linspace(0, travel, count):
        displaced = moving.translate(axis * distance)
        for part in fixed:
            overlap = volume(displaced ^ part)
            require(overlap <= EPS, f"assembly collision at {distance:.3f} mm ({overlap:.4g} mm³)")
            worst = max(overlap, worst)
    return dict(samples=count, travel_mm=float(travel), max_overlap_mm3=worst)


@dataclass
class Assembly:
    parts: dict[str, Solid]
    cuts: list[dict] = field(default_factory=list)
    guards: dict[str, list[Solid]] = field(default_factory=dict)
    pin_axes: dict[str, np.ndarray] = field(default_factory=dict)

    def cut_frame(self, cut):
        keys(cut, ["parent", "child", "origin_mm", "normal", "joints"], ["x_axis"])
        parent, child = cut["parent"], cut["child"]
        require(isinstance(parent, str) and parent in self.parts and parent not in self.pin_axes,
                f"unknown parent {parent}")
        require(isinstance(child, str) and re.fullmatch("[a-z][a-z0-9_-]{0,47}", child)
                and child not in self.parts and not child.startswith("pin_") and child != "world",
                "child must be a unique lowercase part ID, excluding world and pin_*")
        origin = vector(cut["origin_mm"], 3, "origin_mm")
        axes = frame(cut)
        require(isinstance(cut["joints"], list) and cut["joints"], "empty joint list")
        return parent, child, origin, axes

    def split(self, cut, wall, *, expected_area=None):
        parent, child, origin, axes = self.cut_frame(cut)
        axis = axes[:, 2]
        joints = [Joint.parse(j, origin, axes, wall) for j in cut["joints"]]
        guards = [j.guards() for j in joints]
        base, cap, report = local_split(self.parts[parent], origin, axis, guards[0][1])
        if expected_area is not None:
            # Each new interface contributes its area twice. Reject even a
            # connected cap if its removal also slices a neighbouring feature.
            area = (base.surface_area()+cap.surface_area()-self.parts[parent].surface_area())/2
            require(abs(area-expected_area) < max(.025, expected_area*1e-4),
                    "plane cuts additional contours")
        reserved = self.guards.setdefault(parent, [])
        for old in reserved:
            require(volume(old ^ cap) <= EPS, "cut crosses a previous joint, change cut order")
        for i, (negative, positive_side) in enumerate(guards):
            for envelope, stock in [(negative, base), (positive_side, cap)]:
                require(volume(envelope - stock) <= EPS,
                        f"joint {i+1}: not enough material for hole, peg root or surrounding wall")
                require(all(volume(envelope ^ old) <= EPS for old in reserved),
                        f"joint {i+1}: overlaps an earlier joint")
            for other in joints[:i]:
                j = joints[i]
                spacing = other.radius + other.radial + j.radius + j.radial + wall
                require(np.linalg.norm(other.center - j.center) >= spacing,
                        "connectors too close together")

        details, pins = [], []
        for i, j in enumerate(joints, 1):
            pin_id = f"pin_{len(self.cuts)+1:02}_{i:02}"
            base, cap, pin, info = j.apply(base, cap, pin_id)
            if pin is not None:
                check_part(pin, pin_id)
                self.parts[pin_id] = pin
                self.pin_axes[pin_id] = axis
                pins.append(pin)
            details.append(info)
        check_part(base, parent)
        check_part(cap, child)
        for i, info in enumerate(d for d in details if "pin" in d):
            info["insertion"] = insertion([base] + pins[:i], pins[i], axis)
        report["insertion"] = insertion([base] + pins, cap, axis)
        report.update(parent=parent, child=child, normal=axis.tolist(), origin_mm=origin.tolist(),
                      x_axis=axes[:, 0].tolist(), joints=details)
        self.parts[parent], self.parts[child] = base, cap
        protected = [j.protected(pair) for j, pair in zip(joints, guards)]
        reserved.extend(pair[0] for pair in protected)
        self.guards[child] = [pair[1] for pair in protected]
        self.cuts.append(report)


def build(source, plan):
    keys(plan, ["version", "cuts"], ["min_wall_mm", "print_rotations_deg", "expected_size_mm"])
    require(type(plan["version"]) is int and plan["version"] == 1, "expected plan version 1")
    require(isinstance(plan["cuts"], list) and plan["cuts"], "empty cut plan")
    check_part(source, "source")
    if "expected_size_mm" in plan:
        bounds = np.array(source.bounding_box())
        expected = vector(plan["expected_size_mm"], 3, "expected_size_mm")
        require(np.allclose(bounds[3:] - bounds[:3], expected, atol=0.05, rtol=0),
                "different source size, check scale and orientation")
    wall = positive(plan.get("min_wall_mm", 1.2), "min_wall_mm")
    assembly = Assembly({"body": source})
    for index, cut in enumerate(plan["cuts"], 1):
        try:
            assembly.split(cut, wall)
        except ValueError as err:
            raise ValueError(f"cut {index}: {err}") from err
    return assembly
