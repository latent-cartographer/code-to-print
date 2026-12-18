"""Manufacturing measurements must not inherit a candidate's identity."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from posture import (DEFAULT, contexts, csv_text, empty_rows, evaluate_csv,
                     evaluate_one, prepare, verify_templates, _delivery_only)
from revision_core import digest, identity, read, save


class DeliveryPosture(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=self.root=Path(tmp.name)
        d=self.dest=root/'delivery'
        for folder in [d/'parts',d/'plate_01',d/'plate_02',root/'master',root/'revision']:
            folder.mkdir(parents=True)
        self.task=dict(workflow='4.6',source_sha256=identity('raw'),revision=dict(pose_test=dict(DEFAULT)))
        self.prefs=dict(process=dict(printer='A1',profile_sha256=identity('preset')),
                        material='PLA',nozzle_mm=.4,density_g_cm3=1.24)
        self.load=dict(children=['arm','hand'],required_nmm=1.25,solid_mass_g=10.,
                       status='pending',measured_nmm=None)
        self.geo=dict(target=dict(load=dict(arm=self.load),angles_deg=dict(arm=dict(X=10))),
                      static=dict(A=[],B=[],C=[]))
        self.fit=dict(pin_groups=dict(A=dict(pin='pin'),B=dict(pin='pin__B'),C=dict(pin='pin__C')))
        save(root/'revision/holding.json',dict(protocol=DEFAULT,joints=dict(arm=self.load),
                                              configurations=dict(full={'geometry':{'arm':identity('old')}})))
        save(d/'parts/assembly.json',dict(manufacturing=self.fit))
        self.summary=dict(schema=2,source_sha256=self.task['source_sha256'],status='review',
                          assembly_sha256=digest(d/'parts/assembly.json'),plates={},files={})
        for k,names in [('plate_01',['arm','pin','pin__B','pin__C']),('plate_02',['hand'])]:
            sample=dict(status='sliced',source_sha256=identity(k),toolpath_sha256=identity(k+'path'),
                        preset_sha256=self.prefs['process']['profile_sha256'])
            save(d/k/'slice.json',sample)
            self.summary['plates'][k]=dict(file=k+'.3mf',sha256=sample['source_sha256'],
                settings_sha256=identity(k+'job'),gcode=sample['toolpath_sha256'],
                evidence={'slice.json':digest(d/k/'slice.json')},parts={n:dict(layer_mm=.12) for n in names})
            self.summary['files'].update({n:identity(n) for n in names})
        self.write()

    def write(self):
        save(self.root/'task.json',self.task)
        save(self.root/'master/preferences.json',self.prefs)
        save(self.dest/'geometry.json',self.geo)
        save(self.dest/'fit.json',self.fit)
        self.summary.update(geometry_sha256=digest(self.dest/'geometry.json'),
                            fit_sha256=digest(self.dest/'fit.json'))
        save(self.dest/'summary.json',self.summary)

    def test_final_sheet_distinguishes_all_pin_choices_from_revision(self):
        prepare(self.root)
        verify_templates(self.root)
        ctx=contexts(self.root)
        final=_delivery_only(ctx)
        self.assertEqual({k for k,n in final},{'delivery-A','delivery-B','delivery-C'})
        self.assertEqual(len({r['fingerprint'] for r in ctx.values()}),4)
        actual=(self.dest/'posture.csv').read_bytes().decode('utf-8-sig')
        self.assertEqual(actual,csv_text(final))
        result=evaluate_csv(final,actual)
        self.assertFalse(result['production_ready'])
        for rec in result['observations']:
            self.assertEqual(rec['status'],'pending')
            self.assertIsNone(rec['measured_nmm'])
            self.assertEqual(rec['delivery']['status'],'review')
            self.assertEqual(rec['kit'],'delivery-'+rec['delivery']['pin_group'])
        arm=final['delivery-A','arm']
        for other in ['revision-full','delivery-B','delivery-C']:
            row=next(empty_rows({(other,'arm'):ctx[other,'arm']}))
            with self.assertRaisesRegex(ValueError,'stale'):
                evaluate_one(dict(row,kit='delivery-A'),arm)
        self.assertEqual(arm['process']['plates']['plate_02']['part_heights_mm'],{'hand':.12})
        self.assertEqual(arm['process']['delivery_status'],'review')
        self.assertEqual(arm['load']['children'],['arm','hand'])

    def test_new_evidence_required_on_load_protocol_plate_or_process_change(self):
        key=('delivery-A','arm')
        for record,field,v in [(self.summary['files'],'hand',identity('other hand')),
                (self.load,'solid_mass_g',11.),(self.task['revision']['pose_test'],'cycles',40),
                (self.prefs['process'],'material_lot','roll 3'),
                (self.summary['plates']['plate_02'],'settings_sha256',identity('changed')),
                (self.summary['plates']['plate_01']['parts']['arm'],'layer_mm',.08)]:
            old=next(empty_rows({key:contexts(self.root)[key]}))
            record[field]=v
            self.write()
            with self.subTest(field=field), self.assertRaisesRegex(ValueError,'stale'):
                evaluate_one(old,contexts(self.root)[key])

    def test_moving_subtree_cannot_borrow_primary_pin_load(self):
        self.load['children'].append('pin')
        self.write()
        self.assertEqual(set(_delivery_only(contexts(self.root))),{('delivery-A','arm')})
        self.fit['pin_groups']['B']['pin']='pin__C'
        self.write()
        with self.assertRaisesRegex(ValueError,'pin group'): contexts(self.root)

    def test_unsliced_or_rigid_jobs_never_get_a_delivery_sheet(self):
        for remove in ('plates','load'):
            plates=self.summary['plates']
            if remove=='plates': self.summary['plates']={}
            else:self.geo.pop('target')
            self.write()
            prepare(self.root)
            self.assertFalse((self.dest/'posture.csv').exists())
            self.assertEqual(set(contexts(self.root)),{('revision-full','arm')})
            (self.dest/'posture.csv').write_text('unexpected')
            with self.assertRaisesRegex(ValueError,'template'):verify_templates(self.root)
            (self.dest/'posture.csv').unlink()
            self.summary['plates']=plates

    def test_stale_gcode_missing_plate_or_invented_measurement_rejected(self):
        self.summary['plates']['plate_02']['gcode']=identity('other path')
        self.write()
        with self.assertRaisesRegex(ValueError,'slice'):contexts(self.root)
        del self.summary['plates']['plate_02']
        self.write()
        with self.assertRaisesRegex(ValueError,'plates'):contexts(self.root)
        del self.summary['files']['hand']
        self.load.update(children=['arm'],measured_nmm=999.)
        self.write()
        with self.assertRaisesRegex(ValueError,'load'):contexts(self.root)

    def test_no_pins_legacy_read_and_regenerated_template_validation(self):
        self.fit['pin_groups']={}
        self.geo['static']=dict(A=[])
        self.task['revision']=None
        self.task['workflow']='4.5'
        self.summary['schema']=1
        self.write()
        verify_templates(self.root)  # old kits predate delivery templates
        self.assertIn(('delivery','arm'),contexts(self.root))
        self.task['workflow']='4.6'
        self.summary['schema']=2
        self.write()
        prepare(self.root)
        for folder in [self.root,self.dest]:
            for name in ['posture.csv','posture-context.json']:
                path=folder/name
                data=path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(ValueError,'template'): verify_templates(self.root)
                path.write_bytes(data+b' ')
                with self.assertRaisesRegex(ValueError,'template'): verify_templates(self.root)
                path.write_bytes(data)
        verify_templates(self.root)
        extra=self.dest/'posture-other.csv'
        extra.write_text('another sample')
        with self.assertRaisesRegex(ValueError,'unexpected'):verify_templates(self.root)
        extra.unlink()
        (self.root/'manifest.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'sealed'): prepare(self.root)


if __name__=='__main__':unittest.main()
