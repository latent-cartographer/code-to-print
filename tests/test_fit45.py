"""Local synthetic print-frame fixtures. No asset, trained parameter or old project is used."""
import copy
import io
import json
from pathlib import Path
import sys
import unittest

import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from articulated_ball import make_ball
from articulated_swivel import make_swivel
from assembly_geometry import EPS, Joint, Solid, volume
from fit45 import optimize
from revision_core import to_mesh, to_solid


def coupon(kind, diameter, depth=6., *, width=24., reverse=False, height=25., yaw=.21):
    """Place the stock along an oblique model axis and rotate back to the bed."""
    blank=Solid.cube([width,width,height],center=True)
    fixed=blank.translate([0,0,-height/2])
    moving=blank.translate([0,0,height/2])
    pin=None
    side='child' if reverse else 'parent'
    if kind in ('ball','swivel'):
        fn=make_ball if kind=='ball' else make_swivel
        fixed,moving,j=fn(fixed,moving,np.eye(4),dict(diameter_mm=diameter))
    else:
        definition=Joint.parse(dict(type=kind,diameter_mm=diameter,depth_mm=depth,
                                    **({'peg_on':side} if kind=='d_peg' else {})),np.zeros(3),np.eye(3),1.2)
        fixed,moving,pin,j=definition.apply(fixed,moving,'bolt')
    mounting=tm.transformations.euler_matrix(.31,-.41,.3)
    mounting[:3,3]=[-18,29,71]
    tobed=tm.transformations.euler_matrix(0,0,yaw)
    tobed[:3,3]=[2.,-3.,0.]
    pos=np.diag([1.,-1.,-1.,1.]) if reverse else np.eye(4)
    j['center_mm']=(mounting@[*j['center_mm'],1])[:3].tolist()
    row=dict(parent='hub',child='rotor',normal=mounting[:3,2].tolist(),
             x_axis=mounting[:3,0].tolist(),origin_mm=mounting[:3,3].tolist(),joints=[j])
    parts={'hub':fixed,'rotor':moving}
    if pin is not None:
        parts['bolt']=pin
    meshes={}
    rig=dict(parts={},cuts=[row])
    for name,solid in parts.items():
        plate=tobed@pos
        plate[2,3]=-solid.transform(plate[:3]).bounding_box()[2]
        rig['parts'][name]=dict(model_to_stl=(plate@np.linalg.inv(mounting)).tolist())
        stl=to_mesh(solid.transform(plate[:3])).export(file_type='stl')
        meshes[name]=tm.load_mesh(io.BytesIO(stl),file_type='stl')
    return rig,meshes


class FitTests(unittest.TestCase):
    def test_ball_bearings_are_untouched_and_roof_scales(self):
        tips=[]
        for size in (5.5,7.5,9.):
            with self.subTest(size=size):
                rig,meshes=coupon('ball',size,width=2.75*size)
                new,extra,result=optimize(rig,meshes)
                self.assertFalse(result['review'])
                self.assertFalse(extra)
                self.assertEqual(result['changed'],['rotor'])
                row=result['checks'][0]
                self.assertGreater(row['roof_z_mm'],row['original_roof_z_mm'])
                self.assertGreater(row['slope_deg'],45.)
                self.assertLess(row['flat_tip_mm'],1.)
                self.assertFalse(row['physical_verified'])
                tips.append(row['roof_z_mm'])
                old=to_solid(meshes['rotor'])
                now=to_solid(new['rotor'])
                self.assertLess(volume(now-old),EPS)
                change=(old-now).transform(np.linalg.inv(row['local_to_stl'])[:3])
                self.assertGreater(change.bounding_box()[2],size/4)
                self.assertGreater(volume(change),EPS)
                self.assertAlmostEqual(meshes['rotor'].volume-new['rotor'].volume,row['removed_mm3'],5)
        self.assertEqual(sorted(set(tips)),tips)

    def test_swivel_short_bridge_or_large_axle(self):
        rig,meshes=coupon('swivel',4.,width=12.)
        new,extra,result=optimize(rig,meshes)
        self.assertFalse(result['changed'])
        self.assertEqual(result['checks'][0]['status'],'not_applicable')
        self.assertIs(new['rotor'],meshes['rotor'])
        rig,meshes=coupon('swivel',10.)
        new,_,result=optimize(rig,meshes)
        self.assertFalse(result['review'])
        row=result['checks'][0]
        old=to_solid(meshes['rotor'])
        now=to_solid(new['rotor'])
        delta=(old-now).transform(np.linalg.inv(row['local_to_stl'])[:3])
        self.assertAlmostEqual(delta.bounding_box()[2],row['original_roof_z_mm'],4)
        self.assertAlmostEqual(delta.bounding_box()[5],row['roof_z_mm'],4)

    def test_bad_roof_fails_closed(self):
        for failure in ('location','axis','thin','missing'):
            with self.subTest(failure=failure):
                rig,meshes=coupon('swivel',10.)
                if failure=='location':
                    rig['cuts'][0]['joints'][0]['center_mm'][0]+=1.
                elif failure=='axis':
                    m=rig['parts']['rotor']['model_to_stl']
                    rig['parts']['rotor']['model_to_stl']=(tm.transformations.euler_matrix(.2,0.,0.)@m).tolist()
                elif failure=='thin':
                    deck=rig['cuts'][0]['joints'][0]['socket_depth_mm']
                    meshes['rotor']=to_mesh(to_solid(meshes['rotor']).trim_by_plane([0,0,-1],-deck-1.5))
                else:
                    meshes['rotor']=tm.creation.box([30,30,60])
                new,extra,result=optimize(rig,meshes)
                self.assertTrue(result['review'])
                self.assertFalse(extra)
                self.assertEqual(result['checks'][0]['status'],'review')
                self.assertIs(new['rotor'],meshes['rotor'])

    def test_tongue_floats_then_joins_and_preloads(self):
        for size,reverse,nozzle in [(6.,False,.4),(6.5,True,.5),(5.,False,.35)]:
            with self.subTest(size=size,reverse=reverse):
                rig,meshes=coupon('d_peg',size,depth=5.8,reverse=reverse)
                original=copy.deepcopy(rig)
                before={k:m.vertices.copy() for k,m in meshes.items()}
                primary,extras,result=optimize(rig,meshes,nozzle_mm=nozzle)
                json.dumps(result,allow_nan=False)
                self.assertFalse(result['review'])
                self.assertFalse(extras)
                self.assertEqual(rig,original)
                for k,m in meshes.items():
                    np.testing.assert_array_equal(m.vertices,before[k])
                row=result['checks'][0]
                name='hub' if reverse else 'rotor'
                self.assertEqual(result['changed'],[name])
                self.assertEqual(row['socket'],name)
                self.assertGreater(row['pad_mm'],0.)
                self.assertGreater(row['residual_shifted_mm'],0.)
                self.assertGreater(row['preload_mm'],row['residual_shifted_mm'])
                self.assertGreaterEqual(row['slot_back_mm']-row['tab_back_mm'],1.5*nozzle)
                for entry in row['insertion']:
                    self.assertGreater(entry['seated_cam_mm3'],EPS)
                    self.assertLess(entry['peak_rigid_mm3'],EPS)
                    self.assertGreater(entry['samples'],20)
                cap=to_solid(primary[name])
                self.assertEqual(len(cap.slice(.10).decompose()),2)
                self.assertEqual(len(cap.slice(row['cam_z_mm']).decompose()),2)
                self.assertEqual(len(cap.slice(row['tab_length_mm']+.10).decompose()),1)
                reread=tm.load_mesh(io.BytesIO(primary[name].export(file_type='stl')),file_type='stl')
                self.assertTrue(reread.is_volume)
                self.assertEqual(reread.body_count,1)

    def test_tight_wall_or_broken_peg_never_silently_passes(self):
        for failure in ('thin','bad_pin','too_small'):
            with self.subTest(failure=failure):
                rig,meshes=coupon('d_peg',3. if failure=='too_small' else 5.,
                                  width=8.1 if failure=='thin' else 15.)
                if failure=='bad_pin':
                    meshes['hub'].apply_translation([.8,0.,0.])
                new,_,result=optimize(rig,meshes)
                self.assertTrue(result['review'])
                self.assertIs(new['rotor'],meshes['rotor'])

    def test_wall_compaction_preserves_skin(self):
        rig,meshes=coupon('d_peg',5.,width=9.,depth=5.2)
        new,_,report=optimize(rig,meshes)
        self.assertFalse(report['review'])
        info=report['checks'][0]
        self.assertGreater(info['slot_compaction'],0.)
        self.assertGreaterEqual(4.5-info['slot_back_mm'],info['wall_mm'])
        self.assertGreater(info['preload_mm'],info['offset_mm'])
        np.testing.assert_allclose(new['rotor'].bounds,meshes['rotor'].bounds)

    def test_pin_families_keep_both_bores(self):
        for diameter in (4.4,6.2):
            rig,meshes=coupon('dowel',diameter)
            p,extra,report=optimize(rig,meshes)
            self.assertFalse(report['review'])
            self.assertIs(p['hub'],meshes['hub'])
            self.assertIs(p['rotor'],meshes['rotor'])
            self.assertEqual(set(extra),{'bolt__B','bolt__C'})
            row=report['checks'][0]
            self.assertEqual(len(row['checks']),2)
            d=row['diameters_mm']
            self.assertLess(diameter,d['A'])
            self.assertLess(d['A'],d['B'])
            self.assertLess(d['B'],row['bore_mm'])
            self.assertLess(d['C'][1],row['bore_mm'])
            self.assertGreater(d['C'][0],row['bore_mm'])
            for check in row['checks']:
                self.assertLess(check['contact_mm3']['A'],EPS)
                self.assertLess(check['contact_mm3']['B'],EPS)
                self.assertGreater(check['contact_mm3']['C'],EPS)
            for k,names in report['pin_groups'].items():
                m=(p|extra)[names['bolt']]
                self.assertTrue(m.is_volume)
                self.assertAlmostEqual(m.extents[2],row['pin_length_mm'],5)
                self.assertEqual(m.euler_number,2 if k=='A' else 0)

    def test_failed_pin_family_is_atomic(self):
        rig,meshes=coupon('dowel',5.)
        second=copy.deepcopy(rig['cuts'][0]['joints'][0])
        second.update(pin='misfit',socket_diameter_mm=9.)
        rig['cuts'][0]['joints'].append(second)
        rig['parts']['misfit']=rig['parts']['bolt']
        meshes['misfit']=meshes['bolt']
        p,extras,result=optimize(rig,meshes)
        self.assertFalse(extras)
        self.assertFalse(result['pin_groups'])
        self.assertEqual(len(result['review']),2)
        self.assertIs(p['bolt'],meshes['bolt'])

    def test_process_and_unrelated_parts(self):
        model=tm.creation.box([8,9,4])
        with self.assertRaises(ValueError):
            optimize({'cuts':[]},{'a':model},nozzle_mm=.2,layer_mm=.25)
        clean,extras,report=optimize(dict(cuts=[]),{'a':model})
        self.assertIs(model,clean['a'])
        self.assertFalse(extras)
        self.assertFalse(report['changed'])
        self.assertFalse(report['review'])
