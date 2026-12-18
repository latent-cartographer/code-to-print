"""Screen the primary delivered assembly, independently of its optional display base."""
from __future__ import annotations

import math

import numpy as np

from assembly_geometry import require
from physical_review import standing_screen, STANCES, STATUS
from revision_core import joints
from revision_motion import matrices, required_path

POSITIONS = (('rest', '中立位'), ('pose', '目标姿态'))


def delivered_standing(rig, models, pose, stance):
    # Spare pins and the loose base must not affect either mass or floor height.
    primary = {n: models[n] for n in rig['parts']}
    transforms = {n: np.eye(4) for n in primary}
    if pose:
        transforms = pose['transforms']
        require(set(primary) <= set(transforms), 'incomplete delivered pose')
        if joints(rig):
            commands = required_path(rig, pose['angles_deg'], 1)
            end = matrices(rig, commands, euler=True)
            require(all(n in end and np.asarray(transforms[n]).shape == (4, 4) and
                        np.allclose(transforms[n], end[n][-1], rtol=0, atol=1.e-6)
                        for n in primary), 'standing and motion use different transforms')
        else:
            require(not pose.get('angles_deg') and all(
                    np.array_equal(transforms[n], np.eye(4)) for n in primary),
                    'fixed assembly has moving parts')
    elif joints(rig):
        raise ValueError('missing delivered pose')
    return standing_screen(primary, rig['parts'], transforms, stance)


def margin_text(value):
    return '未确定' if value is None else f'{value:+.3f} mm'


def standing_issues(standing):
    stance = standing['stance']
    require(stance in STANCES and standing['physically_verified'] is False,
            'invalid standing screen')
    needed = {'biped': 2, 'quadruped': 4}.get(stance)
    if needed is None:
        return []
    issues = []
    for key, label in POSITIONS:
        row = standing[key]
        margin = row['margin_mm']
        if (row['status'] == 'within' and row['contact_feet'] == needed and
                margin is not None and math.isfinite(margin) and margin > 0):
            continue
        reason = STATUS.get(row['status'], STATUS['unknown'])
        issues.append(f'独立站立待复核 · {label} · {reason} · 裕量 {margin_text(margin)}')
    return issues
