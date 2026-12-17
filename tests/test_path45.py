"""4.5 support tests. Synthetic solids and minimal, local A1 extrusion fixtures."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET
import zipfile

import numpy as np
import trimesh as tm

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import a1_project as ap
from articulated_ball import make_ball
from assembly_geometry import Solid
from path45 import Socket, _plan, audit, paint
from path45_scan import _petals, _socket, _spring
from revision_core import to_mesh


def rig(j, name='cap', transform=None):
    t=np.eye(4) if transform is None else transform
    return dict(parts={name:dict(model_to_stl=t.tolist())},
                cuts=[dict(normal=[0,0,1],x_axis=[1,0,0],origin_mm=[0,0,0],
                           parent='post',child=name,joints=[j])])


def bore():
    return dict(type='peg',center_mm=[0,0,0],diameter_mm=1.6,socket_diameter_mm=2.,socket_depth_mm=1.)


def project(path,models):
    cfg=dict(printer_settings_id='Bambu Lab A1 0.4 nozzle',layer_height='0.2',
             nozzle_diameter=['0.4'],initial_layer_print_height='0.2')
    ap.write_project(path,models,cfg,'BambuStudio-2',{},[256]*3)


def fixture_gcode(*, extra='',close=6):
    lines=['M83','G90','; CHANGE_LAYER','; LINE_WIDTH: 0.4','; LAYER_HEIGHT: 0.2']
    for i in range(1,8):
        z=round(i*.2,2)
        lines.extend([f'; Z_HEIGHT: {z}',f'G1 Z{z}',
                      '; start printing object, unique label id: 41',
                      '; FEATURE: Outer wall',
                      'G1 X126.2 Y126.2','G1 X129.8 E.1','G1 Y129.8 E.1',
                      'G1 X126.2 E.1','G1 Y126.2 E.1'])
        if i<close:
            lines.extend(['G1 X129.2 Y128','G2 X129.2 Y128 I-1.2 J0 E.2'])
        else:
            lines.extend(['G1 X126 Y128','G1 X130 Y128 E.1'])
        lines.append('; stop printing object, unique label id: 41')
        if i==2:lines.append(extra)
    return ('\n'.join(lines)+'\n').encode()


def archive(path,raw,*,lose_paint=False):
    """Bind a tiny synthetic deposition program to a slice-labelled copy."""
    work=path.parent
    (work/'plate_1.gcode').write_bytes(raw)
    with zipfile.ZipFile(path) as src,zipfile.ZipFile(work/'check.3mf','w') as dest:
        for name in src.namelist():
            blob=src.read(name)
            if name==ap.SET:
                tree=ET.fromstring(blob)
                obj=tree.find('object')
                e=ET.SubElement(tree.find('plate'),'model_instance')
                ET.SubElement(e,'metadata',key='object_id',value=obj.get('id'))
                ET.SubElement(e,'metadata',key='identify_id',value='41')
                blob=ET.tostring(tree)
            if lose_paint:blob=blob.replace(b' paint_supports="8"',b'')
            dest.writestr(name,blob)
        dest.writestr('Metadata/plate_1.gcode',raw)


class PathTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'test.3mf'
        stock=Solid.cube((4,4,1.4)).translate([-2,-2,0])
        hole=Solid.cylinder(1.25,1.,circular_segments=32).translate([0,0,-.25])
        self.models={'cap':to_mesh(stock-hole)}
        self.data=rig(bore())
        project(self.path,self.models)

    def run_slice(self,**options):
        paint(self.path,self.data,self.models,{})
        archive(self.path,fixture_gcode(**options))
        result=audit(self.path,self.path.parent,self.data,self.models,{})
        json.dumps(result,allow_nan=False)
        return result

    def test_partial_project_and_nonprinting_crossings(self):
        ignored='; FEATURE: Support\nG1 X126 Y128\nG1 X130\n; WIPE_START\nG1 X126 E.01\n; WIPE_END'
        result=self.run_slice(extra=ignored)
        self.assertEqual(result['status'],'passed')
        self.assertEqual(result['layers']['cap']['label'],41)
        self.assertEqual(result['targets'][0]['closure_z_mm'],1.2)
        self.assertAlmostEqual(result['targets'][0]['last_open_diameter_mm'],2,delta=.01)
        self.assertEqual(result['extraction']['counts']['arcs'],5)

    def test_support_intrusion_across_unrelated_labels_and_line_width(self):
        # Endpoints and centreline miss the bore. The swept bead overlaps.
        text='; FEATURE: Support interface\nG1 X120 Y129.1\nG1 X136 E.1'
        result=self.run_slice(extra=text)
        self.assertEqual(result['status'],'review')
        self.assertEqual(result['targets'][0]['support_intrusion_z_mm'],[.4])

    def test_unexpected_early_closure(self):
        result=self.run_slice(close=3)
        self.assertIn('early_or_missing_closure',result['targets'][0]['flags'])

    def test_archive_and_project_tamper(self):
        paint(self.path,self.data,self.models,{})
        archive(self.path,fixture_gcode(),lose_paint=True)
        with self.assertRaisesRegex(ValueError,'paint lost'):
            audit(self.path,self.path.parent,self.data,self.models,{})
        archive(self.path,fixture_gcode())
        (self.path.parent/'plate_1.gcode').write_bytes(fixture_gcode(close=3))
        with self.assertRaisesRegex(ValueError,'G-code differs'):
            audit(self.path,self.path.parent,self.data,self.models,{})
        with self.assertRaisesRegex(ValueError,'sliced archive'):
            paint(self.path.parent/'check.3mf',self.data,self.models,{})

    def test_empty_and_unsupported_rigs_do_not_masquerade_as_passed(self):
        self.assertEqual(paint(self.path,{},self.models,{})['status'],'not_applicable')
        result=paint(self.path,rig(dict(type='hinge')),self.models,{})
        self.assertEqual(result['status'],'review')

    def test_renamed_off_axis_cup_and_free_petals(self):
        p=Solid.cube((16,16,22),center=True).translate([0,0,-11])
        _,cup,j=make_ball(p,p.translate([0,0,22]),np.eye(4),dict(diameter_mm=7))
        tf=tm.transformations.rotation_matrix(.68,[0,0,1])
        tf[:3,3]=[12,-3,2.9]
        name='moving_turret'
        m=to_mesh(cup).apply_transform(tf)
        pair=rig(j,name,tf)
        sites,pins,flags=_plan(pair,{name:m},{},.4)
        self.assertEqual((pins,flags),(set(),[]))
        site,=sites
        self.assertAlmostEqual(site.mouth[2],2.9)
        take=site.blockers(m)
        soles=abs(m.triangles[:,:,2]-2.9).max(1)<.00001
        self.assertTrue(take.any() and soles.any())
        self.assertFalse((take&soles).any())
        self.assertGreater(site.radius,site.sleeve)
        self.assertGreater(site.sleeve,site.bore)

    def test_flipped_d_peg_and_tilted_socket(self):
        j=dict(bore(),type='d_peg',peg_on='child')
        t=tm.transformations.rotation_matrix(np.pi,[1,0,0])
        d=rig(j)
        d['parts']['post']=dict(model_to_stl=t.tolist())
        site,=_plan(d,{'post':None},{},.4)[0]
        self.assertEqual((site.name,site.side,site.upright),('post','parent',True))
        t=tm.transformations.rotation_matrix(.5,[1,0,0])
        site,=_plan(rig(bore(),transform=t),self.models,{},.4)[0]
        report=_socket(np.empty((0,8)),site,np.zeros(3),.2,.2)
        self.assertIn('non_vertical_socket',report['flags'])

    def test_dowel_both_sides_and_grades_on_a_partial_plate(self):
        j=dict(bore(),type='dowel',pin='shaft')
        d=rig(j); d['parts']['post']=d['parts']['cap']
        parts={k:None for k in ['post','cap','shaft','shaft__C','another']}
        sites,pins,_=_plan(d,parts,{},.4)
        self.assertEqual(len(sites),2)
        self.assertEqual(pins,{'shaft','shaft__C'})
        self.assertTrue(np.allclose(sites[0].axes[:,2],-sites[1].axes[:,2]))
        del parts['post']
        self.assertEqual(len(_plan(d,parts,{},.4)[0]),1)

    def test_air_printing_and_joined_petals(self):
        j=dict(type='ball',petal_count=4)
        s=Socket('shell','shell',0,'child',j,{},np.zeros(3),np.eye(3),1,2,4,1.8,.4)
        lines=[[x,.7*y,x,1.0*y,.6,.2,.4,0] for x in (-1,1) for y in (-1,1)]
        clean=np.asarray(lines,float); pads=clean.copy();pads[:,4]=.2;pads[:,7]=1
        flags=[]
        landing=_petals(np.vstack((clean,pads)),s,.6,.4,.2,flags)
        self.assertEqual(flags,[])
        self.assertAlmostEqual(landing['support_gap_mm'],.2)
        self.assertEqual(len(landing['petals']),4)
        _petals(clean,s,.6,.4,.2,flags)
        self.assertIn('unsupported_or_fused_lip',flags)
        flags=[]
        _petals(np.vstack((clean,pads,[-1,.7,1,.7,.6,.2,.4,0])),s,.6,.4,.2,flags)
        self.assertIn('lost_or_joined_petals',flags)

    def test_isolated_spring_is_verified_across_layers_and_brim_is_not_plastic_stock(self):
        from path45_scan import _isolated_tab
        fit=dict(cam_x_mm=1.4,tab_length_mm=.6,tab_back_mm=2.8,
                 slot_back_mm=3.6,tab_half_mm=1.2,slot_half_mm=1.9)
        s=Socket('part','part',0,'child',bore(),fit,np.zeros(3),np.eye(3),1.,4.,1.2,1.,.4)
        lines=[]
        for h in (.2,.4,.6,.8):
            lines.append([3.8,-1,3.8,1,h,.2,.4,0])
            lines.append([1.65,0,2.6 if h<.8 else 3.8,0,h,.2,.4,0])
        def inspect(rows,aux=()):
            flags=[]
            _isolated_tab(np.asarray(list(aux)+rows),s,np.zeros(3),np.asarray(rows),.2,.2,flags)
            return flags
        self.assertEqual(inspect(lines),[])
        self.assertIn('brim_in_tab_relief',inspect(lines,[[0,0,5,0,.2,.2,.4,2]]))
        self.assertEqual(inspect(lines,[[7,0,5,0,.2,.2,.4,2]]),[])
        self.assertIn('missing_or_split_tab_island',inspect(lines[:1]+lines[2:]))
        moved=np.array(lines).copy()
        moved[3,[1,3]]+=.8
        self.assertIn('disconnected_tab_layers',inspect(moved.tolist()))
        self.assertIn('disconnected_tab_root',inspect(lines[:-1]))
        moved=np.array(lines).copy()
        moved[1,2]=3.8
        self.assertIn('fused_tab_island',inspect(moved.tolist()))

    def test_spring_appears_then_fuses_with_wall(self):
        fit=dict(tab_tip_mm=1.8,cam_x_mm=1.4,tab_length_mm=1.2,tab_back_mm=2.8,
                 slot_back_mm=3.6,tab_half_mm=1.2,slot_half_mm=1.9,cam_z_mm=.5)
        s=Socket('part','part',0,'child',bore(),fit,np.zeros(3),np.eye(3),1.,4.,1.2,1.,.4)
        lines=[]
        for i in range(1,9):
            h=i*.2
            lines.append([3.8,-1,3.8,1,h,.2,.4,0])
            lines.append([2 if i==1 else 1.6,0,2.6 if i<=6 else 3.8,0,h,.2,.4,0])
        flags=[]
        info=_spring(np.asarray(lines),s,0,.2,flags)
        self.assertEqual(flags,[])
        self.assertEqual(info['free_layers'],6)
        self.assertAlmostEqual(info['min_clearance_mm'],.8,delta=.02)
        lines[3][2]=3.8
        _spring(np.asarray(lines),s,0,.2,flags)
        self.assertIn('tab_back_or_side_gap',flags)


if __name__=='__main__':unittest.main()
