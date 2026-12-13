"""Find a nearby forearm swivel when a fixed wrist cut has too little stock."""
from __future__ import annotations

import manifold3d as md
import numpy as np

from articulated_swivel import Swivel
from assembly_geometry import EPS, Solid, frame, local_split, unit, vector, volume


def _local(source, origin, axes):
    return source.transform(np.column_stack([axes.T, -axes.T @ origin]))


def _patch(local, z):
    mark = md.CrossSection.circle(.05, 12)
    patches = [p for p in local.slice(float(z)).decompose() if (p ^ mark).area() > 0]
    if len(patches) == 1:
        return patches[0]


def _align(source, origin, axes, diameter):
    """Fit the local arm direction from nearby, connected section centres."""
    local = _local(source, origin, axes)
    levels = np.linspace(-diameter, diameter, 9)
    centres = []
    for z in levels:
        patch = _patch(local, z)
        if patch is None:
            return axes
        centres.append(np.array(patch.bounds()).reshape(2, 2).mean(axis=0))
    slope = np.polyfit(levels, centres, 1)[0]
    if np.linalg.norm(slope) > .5:
        return axes
    z = unit(axes @ np.r_[slope, 1.])
    y = unit(np.cross(z, axes[:, 0]))
    return np.column_stack([np.cross(y, z), y, z])


def _seat(local, back, fit):
    """Rank stock by the largest circle common to the full socket span."""
    span = fit.depth+fit.wall
    common = md.CrossSection.circle(1.5*fit.diameter, 64)
    for z in np.linspace(-back, span-back, int(np.ceil(span/.5))+1):
        patch = _patch(local, z)
        if patch is None:
            return
        common = common ^ patch
        if common.is_empty():
            return
    low, high = fit.groove+fit.wall, 1.5*fit.diameter
    best = common.offset(-low, circular_segments=32)
    if best.is_empty():
        return
    for _ in range(10):
        mid = (low+high)/2
        inner = common.offset(-mid, circular_segments=32)
        if inner.is_empty():
            high = mid
        else:
            best, low = inner, mid
    xy = np.array(best.bounds()).reshape(2, 2).mean(axis=0)
    if np.linalg.norm(xy) <= fit.diameter/2:
        return np.r_[xy, -back]


def _diagonal(solid):
    lo, hi = np.array(solid.bounding_box()).reshape(2, 3)
    return np.linalg.norm(hi-lo)


def wrist_variants(source, cut, options, wall):
    """Yield up to three nearby cut plans, referenced to a validated fixed hand.

    The input may already be only a torso. Compare size and volume with the
    original hand rather than estimating model height from that remainder.
    The caller still enforces earlier joint reservations and assembly motion.
    """
    origin = vector(cut["origin_mm"], 3, "origin_mm")
    original = frame(cut)
    fit = Swivel(dict(options, min_wall_mm=wall))
    marker = Solid.sphere(.4, 12)
    try:
        _, reference, _ = local_split(source, origin, original[:, 2], marker.translate(origin))
    except ValueError:
        return
    length, hand_volume = _diagonal(reference), volume(reference)
    axes = _align(source, origin, original, fit.diameter)
    local = _local(source, origin, axes)
    guards = fit.guards()
    count = 0
    step = fit.diameter/4
    for back in np.arange(0., min(.25*length, 2*fit.diameter)+.001, step):
        uvw = _seat(local, back, fit)
        if uvw is None:
            continue
        centre = origin+axes @ uvw
        pose = np.column_stack([axes, centre])
        try:
            base, hand, _ = local_split(source, centre, axes[:, 2], marker.translate(centre))
            # Keep at least 98% of the original hand material in the same piece,
            # and reject a split that cuts another attached outline.
            if not (.95*length <= _diagonal(hand) <= 1.25*length
                    and .98*hand_volume <= volume(hand) <= 1.5*hand_volume):
                continue
            if volume(reference-hand) > .02*hand_volume:
                continue
            area = (base.surface_area()+hand.surface_area()-source.surface_area())/2
            patch = _patch(_local(source, centre, axes), 0)
            if patch is None or abs(area-patch.area()) >= max(.025, area*1e-4):
                continue
            if any(volume(g.transform(pose)-s) > EPS for g, s in zip(guards, (base, hand))):
                continue
        except ValueError:
            continue
        yield dict(parent=cut["parent"], child=cut["child"], normal=axes[:, 2].tolist(),
                   x_axis=axes[:, 0].tolist(), origin_mm=centre.tolist(),
                   joints=[dict(type="swivel", options=dict(options))])
        count += 1
        if count == 3:
            return
