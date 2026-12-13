"""Conservative shoulder proposals for upright figures with outstretched arms."""
from copy import deepcopy
from dataclasses import replace

import numpy as np

from assembly_geometry import Assembly, frame, require
from assembly_landmarks import Candidate, nearest, perimeter, sections
from assembly_planner import stock_grid


def _candidates(top, core, h, sign):
    """Require a shoulder-sized, isolated contour continuing into an arm."""
    candidates = []
    for yaw in (0, -30, 30, -60, 60):
        angle = np.deg2rad(yaw)
        normal = [sign*float(np.cos(angle)), float(np.sin(angle)), 0.]
        basis = frame(dict(normal=normal, x_axis=[0, 0, 1])).T
        levels = core @ normal + (np.arange(5, 30)+.5)*.01*h
        rows = sections(top, basis, levels, .00065*h*h)
        for i in range(1, len(rows)-11):
            for sec in rows[i]:
                dx, dy, dz = (sec.center-core)/h
                if not (.08 < sign*dx < .155 and abs(dy) < .08 and abs(dz) < .065
                        and .0025 < sec.area/h**2 < .009 and sec.size.max() < .125*h):
                    continue
                length = perimeter(sec)
                compact = 4*np.pi*sec.area/length**2
                if compact < .74:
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
                    candidates.append(Candidate("shoulders", sec, basis, score, 0., lip, length))
    return sorted(candidates, key=lambda hit: -hit.score)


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
            decisions.append(dict(hit.summary(), landmark=name, child=child,
                                  candidates=len(candidates), rejected=list(reasons)))
            break
        else:
            skipped.append(dict(landmark=name, candidates=len(candidates),
                                reasons=list(reasons) or ["no separable, extended upper arm"]))
    return result, decisions, skipped
