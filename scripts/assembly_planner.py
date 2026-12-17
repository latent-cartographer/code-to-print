"""Choose fixed joints on real sections and prove each proposal with the V1 geometry engine."""
from __future__ import annotations

from dataclasses import replace
import math

from matplotlib.path import Path
import numpy as np
from scipy.ndimage import distance_transform_edt

from assembly_geometry import Assembly, check_part, positive, require
from assembly_landmarks import DEFAULT, REGIONS, align_limb, scan, sections, nearest, measure


def stock_grid(local, center, width, start, end):
    """Erode the intersection of sampled stock; the exact solid guards remain authoritative."""
    pitch = max(.20, width/140)
    axis = np.arange(-math.ceil(width/pitch), math.ceil(width/pitch)+1)*pitch
    coords = np.stack(np.meshgrid(axis, axis), axis=-1)
    samples = coords.reshape(-1, 2)
    inside = (np.linalg.norm(samples, axis=1) < width)
    for z in np.linspace(start, end, min(128, max(5, math.ceil(end-start)+1))):
        valid = np.zeros(inside.sum(), bool)
        points = samples[inside] + center[:2]
        for poly in local.slice(float(center[2]+z)).to_polygons():
            if np.all(poly.max(0) >= center[:2]-width) and np.all(poly.min(0) <= center[:2]+width):
                valid ^= Path(poly).contains_points(points)
        inside[inside] = valid
        if not valid.any():
            break
    distance = distance_transform_edt(inside.reshape(coords.shape[:2])) * pitch
    return coords, distance - .8*pitch


def connector_options(source, hit, axes, wall, magnetic, flat_neck=False):
    """Size a pair along the broadest viable chord, or a centred integral key."""
    p = hit.section.center
    local = source.transform(np.column_stack([axes, np.zeros(3)]))
    center = axes @ p
    width = max(hit.section.size)*.6
    region = hit.region
    # For a trunk with arms hanging below its waist, preserve the neck
    # as another possible print face instead of resting it on a peg tip.
    if region == "waist" or flat_neck:
        for d in ((5, 4) if region == "waist" else (4, 3)):
            depth = d + .5
            span = depth + .4 + wall
            grid, room = stock_grid(local, center, width, -span, span)
            pts = grid[room >= d/2 + wall + .2]
            if len(pts) < 2:
                continue
            # Use a near-central pair and penalize an unnecessarily wide bridge.
            goal = 2.4*d
            pivots = pts[np.argmin(np.sum(pts**2, axis=1))]
            dist = np.linalg.norm(pts-pivots, axis=1)
            best = None
            for first in pts[np.argsort(abs(dist-goal/2))[:64]]:
                gaps = np.linalg.norm(pts-first, axis=1)
                error = np.linalg.norm(pts+first, axis=1) + 2*abs(gaps-goal)
                error[gaps < d+.4+wall] = np.inf
                k = error.argmin()
                if np.isfinite(error[k]) and (best is None or error[k] < best[0]):
                    best = error[k], [first, pts[k]]
            if best:
                yield [dict(type="dowel", diameter_mm=d, depth_mm=depth,
                            offset_mm=v.round(4).tolist()) for v in best[1]]
    if magnetic and region == "wrists":
        sizes = [(3, 2)]
    elif region == "wrists":
        sizes = [(4, 3.5), (3, 3)]
    elif region == "knees":
        sizes = [(5, 4.5), (4, 4)]
    else:
        sizes = [(6, 6), (5, 5), (4, 4)]
    for d, depth in sizes:
        magnet = magnetic and region == "wrists"
        radial, axial = (.15, .1) if magnet else (.2, .4)
        far = depth+axial+wall
        grid, room = stock_grid(local, center, width, -far if magnet else -wall, far)
        if room.max() < d/2 + radial + wall:
            continue
        score = room - .12*np.linalg.norm(grid, axis=2)
        score[room < d/2 + radial + wall] = -np.inf
        offset = grid.reshape(-1, 2)[score.argmax()]
        yield [dict(type="magnet" if magnet else "d_peg", diameter_mm=d, depth_mm=depth,
                    radial_clearance_mm=radial, offset_mm=offset.round(4).tolist())]


def check_cap(cap, hit, height):
    lo, hi = np.array(cap.bounding_box()).reshape(2, 3)
    length = np.linalg.norm(hi-lo)/height
    relative_volume = cap.volume()/height**3
    if hit.region == "wrists":
        require(.085 < length < .228 and .000055 < relative_volume < .00038,
                "extremity outside hand scale")
    if hit.region == "knees":
        require(.19 < length < .49 and .00036 < relative_volume < .004,
                "extremity outside lower-leg scale")
    if hit.region=="neck" and hit.family in ("short-limbed","quadruped"):
        require(hit.peak_width>0 and hi[0]-lo[0]>=.90*hit.peak_width and
                .09*height<hi[2]-lo[2]<.9*height and relative_volume>.001,
                "separated cap does not contain the measured head lobe")
    elif hit.region == "neck":
        require(.165 < length < .53 and .00048 < relative_volume < .009,
                "extremity outside head scale")
    if hit.region == "waist":
        require(hi[2]-lo[2] >= height*.31, "not a trunk section")


def attempt(assembly, hit, parent, child, sign, height, wall, magnetic):
    axes = hit.basis * np.array([[1], [sign], [sign]])
    source = assembly.parts[parent]
    cut = dict(parent=parent, child=child, normal=axes[2].tolist(), x_axis=axes[0].tolist(),
               origin_mm=hit.section.center.tolist())
    reason = "insufficient stock for fixed joint"
    flat_neck = hit.region == "neck" and "lower" in assembly.parts
    for joints in connector_options(source, hit, axes, wall, magnetic, flat_neck):
        cut["joints"] = joints
        # Copy containers, not immutable meshes. A failed boolean or collision
        # check must leave no pins, names, guards or report entries behind.
        trial = replace(assembly, parts=assembly.parts.copy(), cuts=assembly.cuts.copy(),
                        guards={k: v.copy() for k, v in assembly.guards.items()},
                        pin_axes=assembly.pin_axes.copy())
        try:
            trial.split(cut, wall, expected_area=hit.section.area)
            check_cap(trial.parts[child], hit, height)
            return trial, cut
        except ValueError as e:
            reason = str(e)
            if "joint " not in reason:
                break
    raise ValueError(reason)


def variants(source, choices, height):
    for hit in choices[:12]:
        if hit.score < .50:
            break
        if hit.region in ("knees", "wrists") and hit.score >= .5:
            yield from align_limb(source, hit, height)
        yield hit
    # The coarse waist grid can coincide with the tip of a hanging hand. Before
    # reversing the waist hierarchy, resample the lower edge of the same valley.
    usable = [h for h in choices[:12] if h.region == "waist" and h.score >= .50]
    if usable:
        edge = min(usable, key=lambda h:h.section.center[2])
        step = height/200
        for shift in (.25, .5, .75):
            levels = edge.section.center[2] + step*(np.arange(-10, 11)-shift)
            rows = sections(source, edge.basis, levels, .00035*height**2)
            sec = nearest(rows[10], edge.section, .02*height)
            if sec is not None:
                prior = abs(levels[10]-source.bounding_box()[2]-.55*height)/(.20*height)
                candidate = measure(rows,10,sec,edge.basis,"waist",height,prior)
                if candidate and candidate.score >= .50:
                    yield candidate
    if choices and choices[-1].score < .50:
        yield choices[-1]


def propose(source, bed, *, regions=DEFAULT, wall=1.2, magnetic=False, allow_empty=False, _scan=None):
    from assembly_orientation import recommend
    check_part(source, "source")
    wall = positive(wall, "min_wall_mm")
    require(regions and set(regions) <= set(REGIONS), "invalid anatomical regions")
    require(not magnetic or "wrists" in regions, "magnet hands require wrists")
    lo, hi = np.array(source.bounding_box()).reshape(2, 3)
    height = hi[2]-lo[2]
    require(wall < height, "min_wall_mm exceeds figure height")
    choices = scan(source, regions) if _scan is None else _scan
    assembly = Assembly({"body": source})
    plan = dict(version=1, expected_size_mm=(hi-lo).round(5).tolist(), min_wall_mm=wall, cuts=[])
    report = dict(planner_version="2.0", regions=list(regions), magnetic_hands=magnetic,
                  decisions=[], skipped=[], orientations={})
    upper = lower = "body"
    targets = [("waist", "torso"), ("neck", "head"),
               ("wrist_neg_x", "hand_neg_x"), ("wrist_pos_x", "hand_pos_x"),
               ("knee_neg_x", "shin_neg_x"), ("knee_pos_x", "shin_pos_x")]
    for name, child in targets:
        region = {"wrist": "wrists", "knee": "knees"}.get(name.split("_")[0], name)
        if region not in regions:
            continue
        parent = lower if region == "knees" else upper
        candidates = choices.get(name, [])
        reasons = {}
        accepted = False
        # Try to leave the waist flat on both parts. Reverse the split if a
        # hanging forearm or a tail would otherwise be severed by the plane.
        for sign in ([1, -1] if region == "waist" else [1]):
            if sign < 0:
                child = "lower"
            for hit in variants(assembly.parts[parent], candidates, height):
                if hit.score < .50:
                    reasons["weak constriction"] = True
                    break
                try:
                    assembly, cut = attempt(assembly, hit, parent, child, sign, height, wall, magnetic)
                except ValueError as err:
                    reasons[str(err)] = True
                    continue
                if region == "waist":
                    if sign > 0:
                        upper = child
                    else:
                        lower = child
                plan["cuts"].append(cut)
                report["decisions"].append(dict(hit.summary(), landmark=name, child=child,
                    normal=cut["normal"], candidates=len(candidates), rejected=list(reasons)))
                accepted = True
                break
            if accepted:
                break
        if not accepted:
            report["skipped"].append(dict(landmark=name, candidates=len(candidates),
                                          reasons=list(reasons) or ["no distinct local valley"]))
    if not plan["cuts"] and allow_empty:
        return assembly, plan, report
    require(plan["cuts"], "no reliable, printable landmarks found; use a manual --plan")
    plan["print_rotations_deg"], report["orientations"] = recommend(assembly, bed)
    return assembly, plan, report
