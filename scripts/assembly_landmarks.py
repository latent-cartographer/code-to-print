"""Geometric landmark search for a single upright figurine. No trained model or STL-specific coordinates."""
from __future__ import annotations

from dataclasses import dataclass

import manifold3d as md
import numpy as np

from assembly_geometry import Solid, frame, require, unit

# Heights are fractions of the mastered Z span. The bands only limit the search.
BANDS = {"waist": (.445, .645, .55), "neck": (.70, .87, .795),
         "knees": (.205, .345, .27)}
REGIONS = (*BANDS, "wrists")
DEFAULT = ("waist", "neck", "wrists")


@dataclass
class Section:
    shape: md.CrossSection
    uv: np.ndarray
    center: np.ndarray
    area: float
    size: np.ndarray


@dataclass
class Candidate:
    region: str
    section: Section
    basis: np.ndarray
    score: float
    recess: float
    lip: float
    perimeter: float
    family: str='upright'
    peak_width: float=0.

    def summary(self):
        return dict(region=self.region, center_mm=self.section.center.round(5).tolist(),
                    normal=self.basis[2].tolist(), area_mm2=round(self.section.area, 2),
                    perimeter_mm=round(self.perimeter, 2), local_narrowing_pct=round(self.recess*100, 1),
                    rim_under_lip_pct=round(self.lip*100, 1), rank_score=round(self.score, 4))


def sections(solid, basis, levels, min_area):
    """Slice once per level. Keep connected outlines separate, including their holes."""
    local = solid.transform(np.column_stack([basis, np.zeros(3)]))
    rows = []
    for h in levels:
        row = []
        for part in local.slice(float(h)).decompose():
            if part.area() < min_area:
                continue
            bounds = np.array(part.bounds()).reshape(2, 2)
            uv = bounds.mean(0)
            row.append(Section(part, uv, np.r_[uv, h] @ basis, part.area(), bounds[1]-bounds[0]))
        rows.append(sorted(row, key=lambda p: -p.area))
    return rows


def nearest(row, sec, reach):
    close = [(np.linalg.norm(p.uv - sec.uv), p) for p in row]
    if close:
        distance, part = min(close, key=lambda pair: pair[0])
        if distance <= reach:
            return part


def perimeter(section):
    return sum(np.linalg.norm(p - np.roll(p, 1, axis=0), axis=1).sum()
               for p in section.shape.to_polygons())


def measure(rows, i, sec, basis, region, height, prior, *, shoulder=False):
    """Compare a valley with the same local component on both sides, never the entire plane."""
    limb = region in ("wrists", "knees")
    reach = height * (.043 if limb else .087)
    far = 6 if region == "wrists" else 10
    sides = []
    for sign in (-1, 1):
        neighbors = [nearest(rows[i + sign*j], sec, reach) for j in range(1, far + 1)]
        if any(n is None for n in neighbors[:3]):
            return
        sides.append([p for p in neighbors if p is not None])
    # A unilateral taper (e.g. the top of a helmet) is not a seam.
    ratios = [max(p.area for p in side) / sec.area for side in sides]
    if not shoulder and (min(ratios) < 1.035 or max(ratios) < 1.14):
        return
    if region == "wrists" and not shoulder and (ratios[1] < 1.18 or ratios[0] < 1.075):
        return
    # Require a local minimum, with some tolerance for small sculpted grooves.
    if not shoulder and any(min(p.area for p in side[:3]) < .94*sec.area for side in sides):
        return
    length = perimeter(sec)
    compact = 4*np.pi*sec.area / max(length**2, 1e-9)
    if compact < (.50 if limb else .35):
        return
    # Fraction of a narrow outer ring covered by nearby stock on either side.
    # This is a local ledge proxy, not a claim of invisibility from all viewpoints.
    ring = sec.shape.offset(.002*height, circular_segments=16) - sec.shape
    cover = sides[0][1].shape + sides[1][1].shape
    lip = (ring ^ cover).area() / max(ring.area(), 1e-9)
    recess = 1 - 1/min(ratios)
    score = (1.8*recess + .55*lip + .45*compact - .65*prior
             - .38*length/height + .25*(1-1/max(ratios)))
    return Candidate(region, sec, basis, score, recess, lip, length)


def trunk(rows, i):
    return rows[i][0] if rows[i] else None


def scan(source, regions=DEFAULT):
    lo, hi = np.array(source.bounding_box()).reshape(2, 3)
    height = hi[2]-lo[2]
    step = height/200
    basis = np.eye(3)
    rows = sections(source, basis, lo[2] + step*np.arange(201), .00035*height**2)
    from morphology import survey,neck_planes
    profile=survey(source,rows=rows)
    if profile['family'] in ('short-limbed','quadruped'):
        neck=neck_planes(source,rows,profile,height) if 'neck' in regions else []
        return {'neck':neck} if neck else {}
    mids = [trunk(rows, i) for i in range(97, 121) if rows[i]]
    require(mids, "no torso cross sections, use a manual --plan")
    core = np.median([s.uv for s in mids], axis=0)
    # Two separated lower limbs and a broader upper trunk guard against props,
    # single pedestals, cylinders, etc. A tail may be a third component.
    paired = 0
    for row in rows[30:73:3]:
        legs = [s for s in row if .001 < s.area/height**2 < .022
                and abs(s.uv[1] - core[1]) < .115*height]
        if any(a.uv[0] < core[0] < b.uv[0] and .48 < a.area/b.area < 2.1
               and abs(a.uv[1]-b.uv[1]) < .065*height for a in legs for b in legs):
            paired += 1
    require(paired >= 4, "uncertain upright two-leg silhouette, use a manual --plan")
    result = {}
    for region in BANDS:
        if region not in regions:
            continue
        low, high, mid = BANDS[region]
        if region=="neck" and profile["neck_candidates"]:
            reference=profile["neck_candidates"][0]["fraction"]
            low,high=min(low,reference-.045),max(high,reference+.035)
            low,high=max(.05,low),min(.95,high)
            if not BANDS[region][0]<=reference<=BANDS[region][1]:
                mid=reference
        for i in range(round(low*200), round(high*200)+1):
            for sec in rows[i]:
                x, y = (sec.uv-core)/height
                if region == "knees":
                    if not (.034 < abs(x) < .30 and abs(y) < .088 and
                            .0014 < sec.area/height**2 < .014):
                        continue
                    name = "knee_" + ("neg_x" if x < 0 else "pos_x")
                else:
                    if abs(x) > .077 or abs(y) > .115 or sec.area/height**2 < .002:
                        continue
                    name = region
                prior = abs(i/200-mid)/(high-low) + (0 if region == "knees" else 3*abs(x))
                hit = measure(rows, i, sec, basis, region, height, prior)
                if hit:
                    if region == "knees":
                        hit.basis = basis * np.array([[1], [-1], [-1]])
                    result.setdefault(name, []).append(hit)
    if "neck" in regions:
        # A pitched head can have a better under-chin plane than any Z slice.
        # Try both tilt directions so that the input can face either way along Y.
        for angle in (15, -15, 30, -30, 45, -45):
            a = np.radians(angle)
            frame = np.array([[1, 0, 0], [0, np.cos(a), np.sin(a)], [0, -np.sin(a), np.cos(a)]])
            fraction=profile['neck_candidates'][0]['fraction'] if profile['neck_candidates'] else .795
            if .70<=fraction<=.87:fraction=.795
            pivot = np.r_[core, lo[2] + fraction*height]
            levels = pivot @ frame[2] + np.arange(-30, 31)*step
            planes = sections(source, frame, levels, .001*height**2)
            for i in range(10, len(planes)-10):
                for sec in planes[i]:
                    x, y, z = abs(sec.center-pivot)/height
                    if x > .077 or y > .115 or z > .075 or sec.area < .002*height**2:
                        continue
                    prior = z/.17 + 3*x + abs(angle)/225
                    hit = measure(planes, i, sec, frame, "neck", height, prior)
                    if hit:
                        result.setdefault("neck", []).append(hit)
    if "wrists" in regions:
        offsets = {}
        # Follow protruding forearms along either horizontal axis and hanging
        # arms downwards. Each side of the torso can contribute at most one hand.
        for axis in [0, 1, 2]:
            frame = np.roll(np.eye(3), 2-axis, axis=0)
            levels = np.arange(lo[axis], hi[axis], step) if axis != 2 else None
            planes = rows if axis == 2 else sections(source, frame, levels, .00035*height**2)
            for i in range(6, len(planes)-6):
                for sec in planes[i]:
                    x, y = (sec.center[:2]-core)/height
                    z = (sec.center[2]-lo[2])/height
                    if not (.43 < z < .85 and .0011 < sec.area/height**2 < .0052
                            and abs(x) > .075 and np.hypot(x, y) > .128
                            and max(sec.size) < .111*height):
                        continue
                    if axis != 2 and abs((x, y)[axis]) < .105:
                        continue
                    sign = -1 if axis == 2 or (x, y)[axis] < 0 else 1
                    ordered = planes if sign == 1 else planes[::-1]
                    index = i if sign == 1 else len(planes)-1-i
                    normal_frame = frame * np.array([[1], [sign], [sign]])
                    hit = measure(ordered, index, sec, normal_frame, "wrists", height,
                                  abs(sec.area/height**2-.002)*80)
                    if hit:
                        name = "wrist_" + ("neg_x" if x < 0 else "pos_x")
                        result.setdefault(name, []).append(hit)
                        # If the narrowest point cannot carry a socket, allow
                        # up to 2.5% of height back along this same forearm.
                        for shift in range(1, min(6, index-5)):
                            s = nearest(ordered[index-shift], sec, height*.028)
                            if s is None or s.area > 1.45*sec.area:
                                break
                            alt = measure(ordered, index-shift, s, normal_frame,
                                          "wrists", height, 0, shoulder=True)
                            if alt:
                                alt.score = hit.score - .065*shift
                                offsets.setdefault(name, []).append(alt)
        for name, group in offsets.items():
            existing = result[name]
            for opt in sorted(group, key=lambda c: -c.score):
                if all(np.linalg.norm(o.section.center-opt.section.center) > .4*step for o in existing):
                    existing.append(opt)
    for choices in result.values():
        choices.sort(key=lambda c: -c.score)
    return result


def align_limb(source, hit, height):
    """Propose a cut facing the distal segment's mass so it can stand on its cut face."""
    p = hit.section.center
    axis = hit.basis[2]
    distal, _ = source.split_by_plane(axis, float(axis @ p))
    marker = Solid.sphere(height*.003, 12).translate(p)
    caps = [s for s in distal.decompose() if (s ^ marker).volume() > 1e-5]
    if len(caps) != 1 or caps[0].volume() < 1e-5:
        return
    cap = caps[0]
    if hit.region == "wrists" and not .000055 < cap.volume()/height**3 < .00038:
        return
    mesh = cap.to_mesh64()
    tri = mesh.vert_properties[:, :3][mesh.tri_verts] - p
    weights = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2]))
    centroid = np.average(tri.sum(axis=1), axis=0, weights=weights) / 4
    if np.linalg.norm(centroid) < 1e-5:
        return
    target = unit(centroid)
    if not .48 < axis @ target < .997:
        return
    for scale in (1., .6):
        tilted = unit(axis*(1-scale) + scale*target)
        basis = frame(dict(normal=tilted.tolist())).T
        levels = tilted @ p + np.arange(-10, 11)*height/200
        planes = sections(source, basis, levels, .00035*height**2)
        for sec in planes[10]:
            if np.linalg.norm(sec.center-p) > height*.019 or sec.area > hit.section.area*1.18:
                continue
            variant = measure(planes, 10, sec, basis, hit.region, height, 0, shoulder=True)
            if variant and variant.lip >= .25:
                variant.score = hit.score + .1*scale
                yield variant
