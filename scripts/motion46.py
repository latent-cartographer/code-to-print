"""Diagnostics on the delivered main assembly, without changing any joint geometry."""
from __future__ import annotations

from collections import Counter, defaultdict
import math

import numpy as np
from scipy.spatial.transform import Rotation

from articulated_motion import LIMITS
from assembly_geometry import positive, require
from revision_core import joints
from revision_motion import matrices, required_path


# Limit solid-intersection work on unusually long chains. A truncated test needs review.
MAX_INTERVALS = 2048


def no_path(reason, *, review=False):
    return dict(status='review' if review else 'not_applicable', reason=reason,
                samples=0, base_samples=0, blocked=0, first_hit=None)


def _travel_bound(screen, target):
    """Upper bound on a single point's path length through nested Euler rotations.

    In a rotating parent's frame a downstream point can be at most the sum of the
    pivot-to-pivot distances plus its radius at the innermost pivot. This also
    covers non-rotating descendants and pins, which follow their rigid owner.
    """
    links = joints(screen.data)
    chains = {'body': ()}
    for cut in screen.data['cuts']:
        chain = chains[cut['parent']]
        child = cut['child']
        chains[child] = chain + (child,) if child in links else chain
        for joint in cut['joints']:
            if 'pin' in joint:
                chains[joint['pin']] = chain

    bound = 0.
    for name, mesh in screen.scene.items():
        radius = travel = 0.
        ref = mesh.vertices
        for link in reversed(chains[name]):
            pivot = np.asarray(links[link]['joints'][0]['center_mm'])
            radius += float(np.linalg.norm(ref-pivot, axis=-1).max())
            rotation = sum(abs(v) for v in target.get(link, {}).values())
            travel += math.radians(rotation)*radius
            ref = pivot
        bound = max(bound, travel)
    return bound


def trajectory(screen, target, nozzle_mm):
    """Refine each original 1° interval, retaining its endpoints and rotation order.

    The nozzle is a scale for sampling, not an allowed overlap. Every moving pair
    is checked with solid intersections at the sampled poses. No claim of CCD.
    """
    pitch = positive(nozzle_mm, 'nozzle_mm')
    base = required_path(screen.data, target, 1.)
    intervals = len(next(iter(base.values())))-1
    # Both the endpoint travel bound and the denser replay assume a straight
    # joint-space segment from rest. Fail closed if the planner gains waypoints.
    for joint, angles in base.items():
        end = [target.get(joint, {}).get(axis, 0.) for axis in 'XYZ']
        expected = np.linspace(np.zeros(3), end, intervals+1)
        require(angles.shape == expected.shape and
                np.allclose(angles, expected, rtol=0., atol=1e-12),
                'nonlinear joint path needs segment-wise verification')
    span = max(abs(v) for arr in base.values() for v in arr[-1])
    if span == 0:
        return no_path('zero rotation')
    bound = _travel_bound(screen, target)
    requested = max(2, math.ceil(bound / (intervals*pitch)))
    factor = min(requested, MAX_INTERVALS//intervals)
    require(factor >= 2, 'insufficient path refinement budget')
    steps = factor*intervals
    commands = {n: np.linspace(arr[0], arr[-1], steps+1) for n, arr in base.items()}
    for joint, anchors in base.items():
        commands[joint][::factor] = anchors
    poses = matrices(screen.data, commands, euler=True)
    bad, marks, checks = screen.evaluate(poses, exact=True)
    hit = None
    if bad.any():
        index = int(np.flatnonzero(bad)[0])
        hit = dict(sample=index, fraction=index/steps, pair=marks[index][0]['pair'],
                   angles_deg={n: row[index].tolist() for n, row in commands.items()})
    reason = ('collision along requested path' if hit else
              'trajectory sampling budget exceeded' if factor < requested else '')
    return dict(status='review' if reason else 'sampled_clear', reason=reason,
                scope='main assembly without base, linear joint XYZ samples only',
                base_samples=intervals+1, samples=steps+1, subdivisions=factor,
                max_step_deg=float(span/steps), point_travel_bound_mm=bound/steps,
                requested_pitch_mm=pitch, blocked=int(bad.sum()), first_hit=hit, checks=checks)


def _first_hits(hits, groups, blocked):
    """Classify only the first pair reported in the screen's traversal order."""
    require(set(hits) == set(np.flatnonzero(blocked)), 'collision evidence mismatch')
    counts = Counter(hits.values())
    groups_per_pair = defaultdict(dict)
    for name, selection in groups.items():
        pairs = Counter(hits[i] for i in range(*selection.indices(len(blocked))) if i in hits)
        for pair, count in pairs.items():
            groups_per_pair[pair][name] = count
    return [dict(pair=list(pair), blocked=count, groups=groups_per_pair[pair])
            for pair, count in sorted(counts.items(), key=lambda row: (-row[1], row[0]))]


def _euler(bearing, tilt, twist):
    """Use the same local axes as revision_motion.matrices, in intrinsic XYZ order."""
    az = math.radians(bearing)
    swing = Rotation.from_rotvec(np.array([math.cos(az), math.sin(az), 0.])*math.radians(tilt))
    angles = (swing*Rotation.from_euler('Z', twist, degrees=True)).as_euler('XYZ', degrees=True)
    return dict(zip('XYZ', map(float, angles)))


def _suggest(screen, name, sample, polar, nozzle_mm):
    """Offer a single-link example, keeping the bearing and twist. Other links rest."""
    bearing, tilt, twist = map(float, polar)
    for scale in (.75, .5, .25):
        candidate = tilt*scale
        xyz = _euler(bearing, candidate, twist)
        limits = LIMITS['ball']
        if any(not limits[k][0] <= v <= limits[k][1] for k, v in xyz.items()):
            continue
        target = {name: xyz}
        trial = trajectory(screen, target, nozzle_mm)
        if trial['status'] == 'sampled_clear':
            return dict(joint=name, sample=sample, bearing_deg=bearing, twist_deg=twist,
                        blocked_tilt_deg=tilt, suggested_tilt_deg=candidate, angles_deg=target,
                        samples=trial['samples'], max_step_deg=trial['max_step_deg'],
                        point_travel_bound_mm=trial['point_travel_bound_mm'])


def diagnose(screen, angles, groups, blocked, hits, nozzle_mm):
    """Keep grid and off-grid tests separate. Never count advice as a recovered pose."""
    rows = _first_hits(hits, groups, blocked)
    suggestions = []
    for name, cut in joints(screen.data).items():
        if cut['joints'][0]['type'] != 'ball' or name not in groups:
            continue
        # Use an isolated, low-twist blocked example. Combined poses cannot justify
        # attributing the failure to any one joint.
        candidates = (i for i in range(*groups[name].indices(len(blocked)))
                      if blocked[i] and angles[name][i,1] > 0
                      and all(not np.any(a[i]) for n,a in angles.items() if n != name))
        sample = min(candidates, key=lambda i: (abs(angles[name][i,2]), angles[name][i,1], i),
                     default=None)
        if sample is None:
            continue
        advice = _suggest(screen, name, sample, angles[name][sample], nozzle_mm)
        if advice:
            suggestions.append(advice)
    return dict(first_hits=rows, alternatives=suggestions)


def verify_motion_evidence(results, rig, pose):
    """Validate reported coverage before relying on the fast (non-replay) verdict."""
    path = results.get('trajectory') or {}
    state = path.get('status')
    require(state in ('sampled_clear', 'review', 'not_applicable'), 'missing trajectory evidence')
    if state == 'review':
        require(path.get('reason') and results.get('review') == path['reason'], 'unreported trajectory issue')
    if state == 'sampled_clear':
        require(path['blocked'] == 0 and path['first_hit'] is None and not path['reason']
                and path['subdivisions'] >= 2 and path['base_samples'] == results['target']['samples']
                and 1 < path['samples'] == 1 + (path['base_samples'] - 1)*path['subdivisions']
                and 0 < path['max_step_deg'] <= .5 + 1e-9
                and 0 <= path['point_travel_bound_mm'] <= path['requested_pitch_mm'] + 1e-9,
                'inconsistent trajectory coverage')
    moving = any(v != 0 for row in pose.get('angles_deg', {}).values() for v in row.values())
    if joints(rig) and moving and state != 'review':
        require(state == 'sampled_clear' and results.get('motion') and
                results['target']['angles_deg'] == pose['angles_deg'], 'missing moving assembly evidence')
    for row in results.get('motion', {}).values():
        require(0 <= row['passed'] <= row['samples'] and row['lost'] == 0 and
                sum(h['blocked'] for h in row['first_hits']) == row['samples'] - row['passed']
                and all(len(h['pair']) == 2 and set(h['pair']) <= rig['parts'].keys() and
                        sum(h['groups'].values()) == h['blocked'] > 0 for h in row['first_hits']),
                'inconsistent pose collision counts')
