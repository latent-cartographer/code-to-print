"""Conservative shoulder proposals for upright figures with outstretched arms."""
from copy import deepcopy
from dataclasses import replace

import numpy as np

from assembly_geometry import Assembly, build, frame, require
from assembly_landmarks import Candidate, nearest, perimeter, scan, sections
from assembly_planner import connector_options, stock_grid


def _broad_root(rows, i, section, core, h, sign):
    """Trace a sleeve back five slices into a larger, compact shoulder.

    A broad torso or a remote thin cylinder alone cannot widen the search.
    The outer candidate must still pass the regular dimensions and arm trace.
    """
    if i < 5:
        return False
    root = section
    for row in reversed(rows[i-5:i]):
        root = nearest(row, root, .023*h)
        if root is None or root.area >= .015*h*h:
            return False
    length = perimeter(root)
    return bool(.08 < sign*(root.center-core)[0]/h < .155 and
                root.area > section.area*1.15 and root.size.max() < .17*h and
                length > 0 and 4*np.pi*root.area/length**2 >= .78)


def _candidates(top, core, h, sign):
    """Require a shoulder-sized, isolated contour continuing into an arm."""
    candidates, outboard = [], []
    for yaw in (0, -30, 30, -60, 60):
        angle = np.deg2rad(yaw)
        normal = [sign*float(np.cos(angle)), float(np.sin(angle)), 0.]
        basis = frame(dict(normal=normal, x_axis=[0, 0, 1])).T
        levels = core @ normal + (np.arange(5, 30)+.5)*.01*h
        rows = sections(top, basis, levels, .00065*h*h)
        for i in range(1, len(rows)-11):
            for sec in rows[i]:
                dx, dy, dz = (sec.center-core)/h
                if not (.08 < sign*dx < .19 and abs(dy) < .08 and abs(dz) < .065
                        and .0025 < sec.area/h**2 < .009 and sec.size.max() < .125*h):
                    continue
                length = perimeter(sec)
                compact = 4*np.pi*sec.area/length**2
                if compact < .74:
                    continue
                extended = sign*dx >= .155
                if extended and not _broad_root(rows, i, sec, core, h, sign):
                    continue
                # A deltoid bump is insufficient. Follow the same limb away
                # from the chest, allowing the forearm to turn progressively.
                branch = sec
                for row in rows[i+1:i+12]:
                    branch = nearest(row, branch, .023*h)
                    if branch is None or branch.area > .011*h*h:
                        break
                else:
                    ring = sec.shape.offset(.002*h, circular_segments=16) - sec.shape
                    cover = nearest(rows[i+1], sec, .023*h).shape
                    before = nearest(rows[i-1], sec, .046*h)
                    if before:
                        cover = cover + before.shape
                    lip = (ring ^ cover).area() / max(ring.area(), 1e-9)
                    score = (compact + .1*lip - 3*abs(abs(dx)-.105) - 2*abs(dz)
                             + .18*min(1., sec.area/(.007*h*h)))
                    (outboard if extended else candidates).append(Candidate("shoulders", sec, basis, score, 0., lip, length))
    # Keep the original proposals and ordering when the normal band is viable.
    return sorted(candidates or outboard, key=lambda hit: -hit.score)


def _copy(assembly):
    """Isolate mutable bookkeeping without duplicating immutable solids."""
    return replace(assembly, parts=assembly.parts.copy(), cuts=assembly.cuts.copy(),
                   guards={k: v.copy() for k, v in assembly.guards.items()},
                   pin_axes=assembly.pin_axes.copy())


def _fit(assembly, hit, upper, child, wall):
    # Centre both the fixed fallback and later motion trials on thick socket
    # stock. Sampling only ranks centres. V1 proves walls, split and insertion.
    basis = hit.basis
    local = assembly.parts[upper].transform(np.column_stack([basis, np.zeros(3)]))
    origin = hit.section.center
    # Approximate the socket depth of the smallest default 5.5 mm ball.
    offsets, stock = stock_grid(local, basis @ origin, max(hit.section.size)*.6, 0, 4.55+wall)
    offset = offsets.reshape(-1, 2)[stock.argmax()]
    cut = dict(parent=upper, child=child, normal=basis[2].tolist(), x_axis=basis[0].tolist(),
               origin_mm=(origin + basis[:2].T @ offset).tolist())
    reason = "insufficient stock for shoulder socket"
    for diameter in (6, 5, 4):
        if stock.max() < diameter/2 + .2 + wall:
            continue
        trial = _copy(assembly)
        cut["joints"] = [dict(type="d_peg", diameter_mm=diameter, depth_mm=diameter)]
        try:
            trial.split(cut, wall, expected_area=hit.section.area)
            return trial, cut
        except ValueError as error:
            reason = str(error)
            if "joint " not in reason:
                break
    raise ValueError(reason)


def _check_arm(cap, core, h, sign):
    lo, hi = (np.array(cap.bounding_box()).reshape(2, 3)-core)/h
    require(min(sign*lo[0], sign*hi[0]) > .034 and lo[2] > -.31 and hi[2] < .22,
            "cap reaches into trunk or outside shoulder band")
    require(.16 < np.linalg.norm(hi-lo) < .55 and .00042 < cap.volume()/h**3 < .003,
            "cap outside arm scale")


def propose_shoulders(source, fixed):
    """Insert shoulders into a V2 plan before its wrists, keeping V1 compatibility."""
    result = deepcopy(fixed)
    cuts = result["cuts"]
    wall = result.get("min_wall_mm", 1.2)
    idx = next((i for i, c in enumerate(cuts) if c["child"].startswith(("hand_", "shin_"))),
               len(cuts))
    assembly = Assembly({"body": source})
    for cut in cuts[:idx]:
        assembly.split(cut, wall)
    upper = "torso" if "torso" in assembly.parts else "body"
    lo, hi = np.array(source.bounding_box()).reshape(2, 3)
    h = hi[2] - lo[2]
    mids = sections(source, np.eye(3), lo[2]+h*np.linspace(.49, .6, 12), .00035*h*h)
    centers = [row[0].uv for row in mids if row]
    core = np.r_[np.median(centers, axis=0), lo[2]+.70*h] if centers else None
    decisions, skipped = [], []
    for sign, side in ((-1, "neg_x"), (1, "pos_x")):
        name, child = "shoulder_"+side, "upper_arm_"+side
        candidates = _candidates(assembly.parts[upper], core, h, sign) if centers else []
        wrist = next((c for c in cuts[idx:] if c["child"] == "hand_"+side), None)
        reasons = {}
        for hit in candidates[:8]:
            try:
                trial, cut = _fit(assembly, hit, upper, child, wall)
                _check_arm(trial.parts[child], core, h, sign)
                # A crossed arm may also carry the opposite wrist. Replay
                # every remaining cut on affected parts before committing.
                replay = _copy(trial)
                for later in cuts[idx:]:
                    if later is wrist:
                        replay.split(dict(later, parent=child), wall)
                    elif later["parent"] == upper:
                        replay.split(later, wall)
            except ValueError as error:
                reasons[str(error)] = True
                continue
            assembly = trial
            cuts.insert(idx, cut)
            idx += 1
            if wrist:
                wrist["parent"] = child
            detail = dict(hit.summary(), landmark=name, child=child,
                          candidates=len(candidates), rejected=list(reasons))
            if sign*(hit.section.center-core)[0] >= .155*h:
                detail["broad_root_confirmed"] = True
            decisions.append(detail)
            break
        else:
            skipped.append(dict(landmark=name, candidates=len(candidates),
                                reasons=list(reasons) or ["no separable, extended upper arm"]))
    return result, decisions, skipped


def _glove_support(arm, shoulder, hit, h):
    """Check local evidence from a proved arm before considering a bulky hand."""
    d = 2 * np.sqrt(hit.section.area/np.pi)
    axis = hit.basis[2]
    displacement = hit.section.center - shoulder["origin_mm"]
    # Require both a whole-figure length range and a distal valley with
    # substantial material on either side. The evidence here is morphological.
    # Connector stock and assembled clearance must pass independently.
    require(hit.region == "wrists" and hit.score >= .5 and hit.recess >= .12 and hit.lip >= .5,
            "no strong distal wrist valley")
    require(.05*h < d < .082*h and 4*np.pi*hit.section.area/hit.perimeter**2 >= .72,
            "non-compact wrist section")
    require(np.dot(axis, shoulder["normal"]) > .65 and axis @ displacement >= 1.6*d
            and axis @ displacement >= .8*np.linalg.norm(displacement), "wrist diverges from arm")
    cap, _ = arm.split_by_plane(axis, float(axis @ hit.section.center))
    require(len(cap.decompose()) == 1, "more than one distal component")
    size = cap.volume()
    require(.00038 <= size/h**3 < .00070 and .1 < size/arm.volume() < .40
            and 1. < size/(d*hit.section.area) < 2.5, "no bounded glove beyond wrist")
    lo, hi = np.array(cap.bounding_box()).reshape(2, 3)
    require(.085 < np.linalg.norm(hi-lo)/h < .228, "tip length outside hand scale")
    return dict(diameter_mm=float(d), distal_volume_mm3=float(size), arm_share=float(size/arm.volume()))


def recover_gloves(source, plan, report, magnetic):
    """Retry a scale-rejected wrist only on a separately isolated upper arm.

    These are proposals. The same wall, cut-area, neutral, motion and export
    tests are mandatory. A skipped side and all explicit constraints survive failure.
    """
    targets = {}
    for skip in report["skipped"]:
        label = skip["landmark"]
        if not label.startswith("wrist_") or "extremity outside hand scale" not in skip["reasons"]:
            continue
        side = label[len("wrist_"):]
        parent, child = "upper_arm_"+side, "hand_"+side
        shoulder = next((c for c in plan["cuts"] if c["child"] == parent), None)
        if shoulder and all(c["child"] != child for c in plan["cuts"]):
            targets[label] = (skip, shoulder, parent, child)
    if not targets:
        return
    options = scan(source, ("wrists",))
    parts = build(source, plan)
    wall = plan.get("min_wall_mm", 1.2)
    bounds = source.bounding_box()
    h = bounds[5] - bounds[2]
    for label, (skip, shoulder, parent, child) in targets.items():
        arm = parts.parts[parent]
        reasons = dict.fromkeys(skip["reasons"])
        hits = options.get(label, [])
        for hit in hits[:12]:
            try:
                local = _glove_support(arm, shoulder, hit, h)
            except ValueError as err:
                reasons[str(err)] = True
                continue
            cut = dict(parent=parent, child=child, normal=hit.basis[2].tolist(),
                       x_axis=hit.basis[0].tolist(), origin_mm=hit.section.center.tolist())
            for connector in connector_options(arm, hit, hit.basis, wall, magnetic):
                trial = _copy(parts)
                cut["joints"] = connector
                try:
                    trial.split(cut, wall, expected_area=hit.section.area)
                except ValueError as err:
                    reasons[str(err)] = True
                    continue
                parts = trial
                plan["cuts"].append(cut)
                report["decisions"].append(dict(hit.summary(), landmark=label, child=child,
                    candidates=len(hits), rejected=list(reasons), verified_arm=local))
                report["skipped"].remove(skip)
                break
            else:
                reasons["no viable connector on isolated arm"] = True
                continue
            break
        else:
            skip["reasons"] = list(reasons)
