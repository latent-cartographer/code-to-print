"""V3/V4 mixed fixed and moving connections in a common coordinate system."""
from __future__ import annotations

from copy import deepcopy

import manifold3d as md
import numpy as np

from articulated_ball import make_ball
from articulated_hinge import make_hinge, hardware_solids
from articulated_motion import LIMITS, collision
from assembly_geometry import (Assembly, EPS, Solid, check_part, frame, insertion, keys,
                               local_split, positive, require, vector, volume)
from assembly_orientation import recommend


def hardware_path(base, cap, matrix, info):
    """Check the tongue, shims and actual screw travel before attaching the next part."""
    tools = hardware_solids(matrix, info)
    axis = matrix[:3, 0]
    path = insertion([base], cap, matrix[:3, 2])
    for name in ("shim_pos", "shim_neg"):
        insertion([base], tools[name], matrix[:3, 2])
    travel = info["screw_length_mm"] + .5
    count = int(np.ceil(travel/.5)) + 1
    worst = 0.
    for distance in np.linspace(0, travel, count):
        for key, sign in (("screw", -1), ("washer_neg", -1), ("washer_pos", 1), ("nut", 1)):
            moved = tools[key].translate(sign*distance*axis)
            for stock in [base, cap]:
                overlap = collision(moved, stock)
                require(overlap <= EPS, f"hinge: {key} blocked during insertion at {distance:.2f} mm")
                worst = max(worst, overlap)
    path.update(mode="clevis", hardware_samples_per_piece=count, hardware_travel_mm=travel,
                hardware_max_overlap_mm3=worst)
    return path


def moving_cut(assembly, cut, wall, *, builder=None):
    parent, child, origin, axes = assembly.cut_frame(cut)
    require(len(cut["joints"]) == 1, "each moving cut must have exactly one pivot")
    joint = cut["joints"][0]
    keys(joint, ["type"], ["options"])
    options = joint.get("options", {})
    require(isinstance(options, dict), "options must be an object")
    require("min_wall_mm" not in options, "set min_wall_mm once at plan level")
    kind = joint["type"]
    require(kind in LIMITS, "invalid pivot")
    pose = np.eye(4)
    pose[:3, :3], pose[:3, 3] = axes, origin
    marker = Solid.sphere(.4, 12).translate(origin)
    source = assembly.parts[parent]
    base, cap, report = local_split(source, origin, axes[:, 2], marker)
    # A connected tip can link two distinct contours. Reject such a cut.
    local = source.transform(np.linalg.inv(pose)[:3])
    disk = md.CrossSection.circle(.1, 12)
    patches = [p for p in local.slice(0).decompose() if (p ^ disk).area() > 0]
    area = (base.surface_area()+cap.surface_area()-source.surface_area())/2
    require(len(patches) == 1 and abs(area-patches[0].area()) < max(.025, area*1e-4),
            "articulation would sever an additional contour")
    reserved = assembly.guards.get(parent, [])
    for old in reserved:
        require(volume(old ^ cap) <= EPS, "moving cut crosses a previous joint")
    if kind == "swivel":
        from articulated_swivel import make_swivel as make
    else:
        make = make_hinge if kind == "hinge" else make_ball
    if builder is not None:
        make = builder
    new_base, new_cap, info = make(base, cap, pose, dict(options, min_wall_mm=wall))
    # Reserve the pivot neighbourhood on both sides. Even a later fixed
    # socket must not cut through a moving surface or a hardware seat.
    radius = 8.5 if kind == "hinge" else max(info["relief_radius_mm"], info["depth_mm"]+wall)
    envelope = Solid.sphere(radius, 32).translate(origin)
    for old in reserved:
        require(volume(envelope ^ old) <= EPS, "pivot overlaps a reserved interface")
        require(volume((base-new_base) ^ old) <= EPS and volume((new_base-base) ^ old) <= EPS,
                "pivot relief damaged an earlier joint")
    if kind == "hinge":
        info["insertion"] = hardware_path(new_base, new_cap, pose, info)
    report.update(parent=parent, child=child, origin_mm=origin.tolist(), normal=axes[:, 2].tolist(),
                  x_axis=axes[:, 0].tolist(), joints=[info], insertion=info["insertion"])
    assembly.parts[parent], assembly.parts[child] = new_base, new_cap
    assembly.guards[parent] = [*reserved, envelope]
    assembly.guards[child] = [envelope]
    assembly.cuts.append(report)


def pivot_cut(cut, kind, options=None):
    result = deepcopy(cut)
    location = np.array(cut["origin_mm"], dtype=float)
    if kind == "ball" and len(cut["joints"]) == 1:
        location += frame(cut)[:, :2] @ np.array(cut["joints"][0].get("offset_mm", [0., 0.]))
    if kind == "hinge":
        # The V2 tangential basis may point in the sagittal direction.
        # A knee needs a lateral pin. Project +X into the selected plane.
        result["x_axis"] = [1, 0, 0]
    result.update(origin_mm=location.tolist(), joints=[dict(type=kind, options=options or {})])
    return result


def pivot_choices(assembly, cut, kind, options, wall):
    """Try the normal centre first. Re-centre tight necks over deep socket stock."""
    yield pivot_cut(cut, kind, options)
    if kind != "ball" or cut["child"] != "head":
        return
    from assembly_planner import stock_grid
    origin = np.array(cut["origin_mm"])
    axes = frame(cut).T
    local = assembly.parts[cut["parent"]].transform(np.column_stack([axes, np.zeros(3)]))
    # Stay inside the same local neck. The grid only ranks candidates.
    # Every proposal must still pass the exact guards and insertion checks.
    for diameter in (6., 5.5):
        radius = diameter/2
        bore = radius + .18
        depth = .30 + np.sqrt(bore**2 - (radius-.12)**2) + bore + wall
        offsets, room = stock_grid(local, axes @ origin, 15., 0, depth)
        distances = np.linalg.norm(offsets, axis=2)
        score = room - .12*distances
        score[distances > 2] = -np.inf
        best = offsets.reshape(-1, 2)[score.argmax()]
        for tilt in (17, 12):
            trial = pivot_cut(cut, kind, dict(diameter_mm=diameter, relief_deg=tilt))
            trial["origin_mm"] = (origin + axes[:2].T @ best).tolist()
            yield trial


def from_fixed(source, fixed, bed, *, waist_ball=False):
    """Reuse V2 landmark detection and retain fixed joints for unsuitable pivots."""
    assembly = Assembly({"body": source})
    wall = fixed.get("min_wall_mm", 1.2)
    plan = dict(version=3, min_wall_mm=wall, expected_size_mm=fixed["expected_size_mm"], cuts=[])
    fallback = []
    for cut in fixed["cuts"]:
        child = cut["child"]
        kind = {"head": "ball", "shin_neg_x": "hinge", "shin_pos_x": "hinge"}.get(child)
        opts = {}
        if waist_ball and child in ("torso", "lower"):
            kind, opts = "ball", {"diameter_mm": 10}
        if kind:
            for selected in pivot_choices(assembly, cut, kind, opts, wall):
                try:
                    moving_cut(assembly, selected, wall)
                except ValueError as err:
                    reason = str(err)
                    continue
                plan["cuts"].append(selected)
                break
            else:
                fallback.append(dict(child=child, requested=kind, reason=reason))
            if child in assembly.parts:
                continue
        assembly.split(cut, wall)
        plan["cuts"].append(cut)
    require(any(c["joints"][0]["type"] in LIMITS for c in plan["cuts"]),
            f"no feasible moving joint, use --auto for a fixed kit or adjust the plan: {fallback}")
    plan["print_rotations_deg"], orientations = recommend(assembly, bed)
    return assembly, plan, dict(fallback=fallback, orientations=orientations)


def automatic(source, bed, *, regions, wall, magnetic, waist_ball):
    from assembly_planner import propose
    require(not waist_ball or "waist" in regions, "--waist-ball needs waist in --regions")
    _, fixed, report = propose(source, bed, regions=regions, wall=wall, magnetic=magnetic)
    a, plan, data = from_fixed(source, fixed, bed, waist_ball=waist_ball)
    data.update(skipped=report["skipped"], regions=report["regions"], landmarks=report["decisions"])
    return a, plan, data


def build_motion(source, plan, bed):
    v4 = plan.get("version") == 4
    optional = ["expected_size_mm", "min_wall_mm", "print_rotations_deg",
                "source_sha256", "step_deg", "holding_nmm"]
    from joint_acceptance import PLAN_FIELDS
    keys(plan, ["version", "cuts"], optional + (list(PLAN_FIELDS) if v4 else []))
    require(type(plan["version"]) is int and plan["version"] in (3, 4), "expected a V3 or V4 plan")
    require(isinstance(plan["cuts"], list) and plan["cuts"], "empty motion plan")
    check_part(source, "source")
    if "expected_size_mm" in plan:
        lo, hi = np.array(source.bounding_box()).reshape(2, 3)
        expected = vector(plan["expected_size_mm"], 3, "expected_size_mm")
        require(np.allclose(hi-lo, expected, atol=.05, rtol=0), "different source size")
    wall = positive(plan.get("min_wall_mm", 1.2), "min_wall_mm")
    a = Assembly({"body": source})
    for index, cut in enumerate(plan["cuts"], 1):
        try:
            a.cut_frame(cut)
            require(all(isinstance(j, dict) for j in cut["joints"]), "invalid joint entry")
            require(v4 or all(j.get("type") != "swivel" for j in cut["joints"]), "swivel requires V4")
            if any(j.get("type") in LIMITS for j in cut["joints"] if isinstance(j.get("type"), str)):
                moving_cut(a, cut, wall)
            else:
                a.split(cut, wall)
        except ValueError as err:
            raise ValueError(f"cut {index}: {err}") from err
    require(v4 or any(c["joints"][0]["type"] in LIMITS for c in a.cuts), "V3 plan requires a moving joint")
    rotations, advice = recommend(a, bed)
    if "print_rotations_deg" not in plan:
        plan["print_rotations_deg"] = rotations
    else:
        specified = plan["print_rotations_deg"]
        require(isinstance(specified, dict) and specified.keys() <= a.parts.keys(),
                "print_rotations_deg must map existing part IDs to [X,Y,Z]")
        for rotation in specified.values():
            vector(rotation, 3, "print rotation")
    return a, plan, dict(orientations=advice)


def coupon(kind):
    require(kind in (*LIMITS, "waist"), "unknown coupon")
    width = {"ball": 13, "hinge": 12, "waist": 18, "swivel": 14}[kind]
    size = [width, width, 44]
    options = {}
    if kind == "waist":
        kind, options = "ball", {"diameter_mm": 10}
    plan = dict(version=4 if kind == "swivel" else 3, expected_size_mm=size, min_wall_mm=1.2,
                cuts=[dict(parent="body", child="tip", origin_mm=[0., 0., 0.], normal=[0, 0, 1],
                           x_axis=[1, 0, 0], joints=[dict(type=kind, options=options)])])
    return size, plan
