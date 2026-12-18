"""Additional evidence for native, single-plate replacement jobs.

Object settings alone miss volume overrides. Plate position in XY can change,
but moving a part below the build surface can remove real material.
"""
from __future__ import annotations

import zipfile
from xml.etree import ElementTree as ET

import numpy as np

import a1_project as ap
from assembly_geometry import require
from revision_core import identity
from standing46 import standing_issues


# Settings that only identify an object in its source file or the UI.
_VOLUME_META = {'name', 'source_file', 'source_object_id', 'source_volume_id',
                'source_offset_x', 'source_offset_y', 'source_offset_z'}
_PLATE_META = {'plater_id', 'plater_name', 'locked', 'gcode_file', 'thumbnail_file',
               'thumbnail_no_light_file', 'top_file', 'pick_file'}


def _metadata(node):
    labels = [e.get('key') for e in node.findall('metadata') if e.get('key')]
    require(len(labels) == len(set(labels)), 'ambiguous duplicate project option')
    return ap.components(node)


def native_rows(path, settings, bed):
    rows, actual, version = ap.load_plate(path)
    require(actual == settings, 'original and current process differ, check prior job')
    with zipfile.ZipFile(path) as z:
        # Object layer overrides are supported, independent variable-height
        # curves/ranges cannot be inferred from the global layer_height value.
        require(not any(name.lower().startswith(('metadata/layer_heights_profile',
                                                'metadata/layer_config_ranges'))
                        for name in z.namelist()), 'variable-height project needs manual review')
        root = ET.fromstring(z.read(ap.SET))
    plate = _metadata(root.find('plate'))
    plate_opts = {k:v for k,v in plate.items() if k not in _PLATE_META}
    for obj in root.findall('object'):
        name = _metadata(obj)['name']
        part, = obj.findall('part')
        options = {k:v for k,v in _metadata(part).items() if k not in _VOLUME_META}
        row = rows[name]
        require(part.get('subtype') == 'normal_part', f'{name}: not a printable solid')
        lo, hi = row['mesh'].bounds + row['translation']
        require(abs(lo[2]) < 1e-5 and np.all(lo[:2] >= -1e-5) and np.all(hi <= np.asarray(bed)+1e-5),
                f'{name}: invalid bed contact or build bounds')
        row['process46'] = identity(dict(plate=plate_opts, volume=options))
    return rows, version


def pin_scope(rig, fit, inventory):
    """A/B/C are alternative sets. Do not offer a partial or mixed grade."""
    dowels = {j['pin'] for cut in rig['cuts'] for j in cut['joints'] if j['type'] == 'dowel'}
    groups = fit.get('pin_groups', {})
    expected = {g:{n:n if g == 'A' else n+'__'+g for n in sorted(dowels)} for g in 'ABC'} if dowels else {}
    require(groups == expected, 'incomplete or mixed pin groups')
    pins = {name for group in groups.values() for name in group.values()}
    require(pins <= set(inventory), 'missing replacement pin')
    return dict(groups=groups, static_groups=sorted(groups),
                main_group='A' if groups else None, physical_verified=False)


def source_gate(delivery, geometry, *, v46, with_base):
    """Only the isolated free-standing warning may be accepted with a checked base."""
    if with_base:
        require(v46 and geometry.get('base', {}).get('status') == 'passed',
                '--with-base requires a checked 4.6 base')
    warnings = standing_issues(geometry['standing']) if v46 else []
    if delivery['status'] == 'digitally_checked' and not delivery['review']:
        require(not warnings, 'missing standing review')
        return []
    require(v46 and delivery['status'] == 'review' and with_base,
            'expected a checked delivery; a standing-only review requires --with-base')
    require(warnings and delivery['review'] == warnings,
            'cannot waive a non-standing delivery issue')
    return warnings


def mounted_gate(mounted, plates, *, v46, with_base, source_warnings):
    require(plates and all(not p['flags'] and p['paths'] in ('passed','not_applicable')
                           for p in plates.values()), 'local slice inspection found a problem')
    require(not mounted.get('review') and mounted.get('physical_verified') is False,
            'manual assembly review needed')
    if not v46:
        return []
    mixed = standing_issues(mounted['standing'])
    require(not (mixed or source_warnings) or with_base,
            'mixed assembly requires a standing review; inspect and use --with-base if appropriate')
    if with_base:
        require(mounted.get('base', {}).get('status') == 'passed', 'unchecked mixed base')
    return mixed
