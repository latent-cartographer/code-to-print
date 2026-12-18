"""Adversarial controls using real, generated A1 projects and assembly gates."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET
import zipfile

import numpy as np
import trimesh as tm

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'scripts'), str(ROOT/'tools')]

import a1_project as ap
from compat46 import mounted_gate, pin_scope, source_gate
from reprint import diff, screen_source
from standing46 import standing_issues


class PriorJob(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.old = self.root/'old.3mf'
        self.settings = dict(printer_settings_id='Bambu Lab A1 0.4 nozzle', layer_height='.12')
        self.bed = [256]*3
        self.rig = dict(parts=dict.fromkeys(['pivot', 'body', 'free']), build_volume_mm=self.bed,
                        cuts=[dict(parent='body', child='pivot', joints=[dict(type='ball', seam={})])])
        self.models = {k:tm.creation.box((10, 10, 15)) for k in self.rig['parts']}
        self.models['base'] = tm.creation.box((30, 30, 4))
        self.summary = self.plate('delivery', self.models)
        self.plate('old', {n:self.models[n] for n in self.rig['parts']})

    def plate(self, name, objects):
        rec = ap.write_project(self.root/(name+'.3mf'), objects, self.settings,
                               'BambuStudio-02.09.00', {}, self.bed)
        return {'plates':{'plate_01':rec}}

    def compare(self, **options):
        return diff(self.root, self.summary, self.old, self.settings, self.rig, **options)

    def change(self, member, fn):
        with zipfile.ZipFile(self.old) as archive:
            blobs = {k:archive.read(k) for k in archive.namelist()}
        tree = ET.fromstring(blobs[member])
        fn(tree)
        blobs[member] = ET.tostring(tree)
        with zipfile.ZipFile(self.old, 'w') as archive:
            for key, data in blobs.items():
                archive.writestr(key, data)

    def move(self, axis, distance):
        def update(root):
            item = root.find('{*}build/{*}item')
            row = item.get('transform').split()
            row[9+axis] = str(float(row[9+axis])+distance)
            item.set('transform', ' '.join(row))
        self.change(ap.MAIN, update)

    def test_xy_layout_is_independent_of_optional_source_pin(self):
        source = ap.digest(self.old)
        self.move(0, 1.5)
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.compare(expected_sha256=source)
        _, kept, evidence = self.compare(expected_sha256=ap.digest(self.old).upper())
        self.assertEqual(set(kept), set(self.rig['parts']))
        self.assertEqual(evidence['decisions']['base'], 'absent_from_prior')
        self.assertEqual(evidence['project'], ap.digest(self.old))
        self.assertNotIn('decisions', self.compare(legacy=True)[2])

    def test_hidden_volume_settings_force_replacement_of_both_seam_halves(self):
        self.change(ap.SET, lambda tree:ET.SubElement(tree.find('object/part'), 'metadata',
                                                    key='extruder', value='2'))
        sent, kept, info = self.compare()
        self.assertEqual(set(sent), {'body','pivot','base'})
        self.assertEqual(set(kept), {'free'})
        self.assertEqual(info['decisions']['pivot'], 'different_process')
        self.assertEqual(info['decisions']['body'], 'paired_replacement')

    def test_do_not_reuse_a_part_cut_below_the_plate(self):
        self.move(2, -.25)
        with self.assertRaisesRegex(ValueError, 'bed contact'):
            self.compare()

    def test_above_or_outside_the_bed_is_not_a_new_layout(self):
        self.move(2, .25)
        with self.assertRaisesRegex(ValueError, 'bed contact'):
            self.compare()
        self.move(2, -.25)
        self.move(0, -300)
        with self.assertRaisesRegex(ValueError, 'build bounds'):
            self.compare()

    def test_reject_ambiguous_or_untracked_print_settings(self):
        self.change(ap.SET, lambda tree:ET.SubElement(tree.find('object'), 'metadata',
                                                    key='extruder', value='1'))
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            self.compare()
        with zipfile.ZipFile(self.old, 'a') as archive:
            archive.writestr('Metadata/layer_heights_profile.txt', 'object_id=1 0.20')
        with self.assertRaisesRegex(ValueError, 'variable-height'):
            self.compare()

    def test_new_repair_rechecks_actual_legacy_assembly_without_writing_to_source(self):
        # Use actual 3MF frames. The third block is an offset torso.
        parts = {name:dict(model_to_stl=np.eye(4).tolist()) for name in ('shin_neg_x','shin_pos_x','body')}
        models = dict(shin_neg_x=tm.creation.box((4,8,10)).apply_translation((-8,0,5)),
                      shin_pos_x=tm.creation.box((4,8,10)).apply_translation((8,0,5)),
                      body=tm.creation.box((20,40,20)).apply_translation((0,15,20)))
        summary = self.plate('archived', models)
        geometry = self.root/'geometry.json'
        geometry.write_text('{"base":{"status":"passed"}}')
        original = ap.digest(geometry)
        delivery = dict(status='digitally_checked', review=[])
        task = dict(workflow='4.5', stance='biped')
        args = (self.root, delivery, summary, dict(parts=parts,cuts=[]), {}, task)
        _, old = screen_source(*args, legacy=True, with_base=False)
        self.assertEqual(old, [])
        with self.assertRaisesRegex(ValueError,'with-base'):
            screen_source(*args, legacy=False, with_base=False)
        result, notes = screen_source(*args, legacy=False, with_base=True)
        self.assertEqual(result['standing']['pose']['status'], 'outside')
        self.assertEqual(len(notes), 2)
        self.assertEqual(delivery['review'], [])
        self.assertEqual(ap.digest(geometry), original)
        task['workflow'] = '4.6'
        with self.assertRaisesRegex(ValueError,'downgrade'):
            screen_source(*args, legacy=True, with_base=False)

    def test_change_to_new_project_requires_fresh_audit(self):
        (self.root/'delivery.3mf').write_bytes(self.old.read_bytes())
        with self.assertRaisesRegex(ValueError, 'changed replacement'):
            self.compare()


class MixedAssembly(unittest.TestCase):
    def setUp(self):
        self.pose = dict(stance='biped', physically_verified=False,
                         rest=dict(status='within', contact_feet=2, margin_mm=1),
                         pose=dict(status='sensitive', contact_feet=2, margin_mm=-1))
        self.notes = standing_issues(self.pose)
        self.mounted = dict(standing=self.pose, base=dict(status='passed'), physical_verified=False)
        self.delivery = dict(status='review', review=self.notes)
        self.plates = dict(one=dict(flags=[], paths='passed'))
        self.opts = dict(v46=True, with_base=True)

    def test_base_is_explicit_and_standing_warnings_survive_mixing(self):
        with self.assertRaisesRegex(ValueError, 'with-base'):
            source_gate(self.delivery, self.mounted, v46=True, with_base=False)
        with self.assertRaisesRegex(ValueError, 'missing standing review'):
            source_gate(dict(status='digitally_checked',review=[]), self.mounted, **self.opts)
        notes = source_gate(self.delivery, self.mounted, **self.opts)
        self.assertEqual(notes, self.notes)
        self.assertEqual(mounted_gate(self.mounted, self.plates, source_warnings=notes, **self.opts), notes)
        for bad in [dict(self.delivery, review=notes+['obstructed bore']),
                    dict(self.delivery, review=[])]:
            with self.assertRaisesRegex(ValueError, 'non-standing'):
                source_gate(bad, self.mounted, **self.opts)
        with self.assertRaisesRegex(ValueError, 'checked 4.6 base'):
            source_gate(self.delivery, dict(self.mounted, base=dict(status='not_applicable')), **self.opts)
        with self.assertRaisesRegex(ValueError, 'checked 4.6 base'):
            source_gate(self.delivery, self.mounted, v46=False, with_base=True)

    def test_mixed_verdict_does_not_inherit_the_original_pass(self):
        with self.assertRaisesRegex(ValueError, 'standing review'):
            mounted_gate(self.mounted, self.plates, v46=True, with_base=False, source_warnings=[])
        for changes in [dict(physical_verified=True), dict(review='motion blocked'),
                        dict(base=dict(status='not_applicable'))]:
            with self.assertRaises(ValueError):
                mounted_gate(dict(self.mounted, **changes), self.plates, source_warnings=self.notes, **self.opts)
        for invalid in [dict(paths='review', flags=[]),dict(paths='passed', flags=['flag'])]:
            with self.assertRaises(ValueError):
                mounted_gate(self.mounted, {'one':invalid}, source_warnings=self.notes, **self.opts)

    def test_pin_sets_match_joint_and_inventory(self):
        rig = dict(cuts=[dict(joints=[dict(type='dowel', pin='pin')])])
        mapping = {'A':{'pin':'pin'},'B':{'pin':'pin__B'},'C':{'pin':'pin__C'}}
        parts = {'pin','pin__B','pin__C'}
        result = pin_scope(rig, {'pin_groups':mapping}, parts)
        self.assertEqual(result['static_groups'], list('ABC'))
        self.assertEqual(result['main_group'], 'A')
        with self.assertRaisesRegex(ValueError, 'missing'):
            pin_scope(rig, {'pin_groups':mapping}, parts-{'pin__C'})
        with self.assertRaisesRegex(ValueError, 'mixed'):
            pin_scope(rig, {'pin_groups':dict(mapping, C=mapping['B'])}, parts)


if __name__ == '__main__':
    unittest.main()
