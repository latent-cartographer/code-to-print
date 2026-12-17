"""Tilted blind dowel holes. Fixtures are constructed without any reference model."""
from pathlib import Path
import sys
import unittest

import numpy as np
import trimesh as tm

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from path45 import Socket
from path45_scan import _socket


def round_bore(angle):
    directions=tm.transformations.rotation_matrix(np.deg2rad(angle),[1,0,0])[:3,:3]
    origin=np.array([0.,0.,10.])
    j=dict(type='dowel',pin_length_mm=8.,diameter_mm=3.4)
    site=Socket('one','two',0,'parent',j,dict(diameters_mm={'A':3.6}),
                origin,directions,2.,2.,4.5,2.,.4)
    def line(x,y,z,kind=0):
        px,py,h=directions@np.array([x,y,z])
        return [px-.012,py,px+.012,py,h+10.06,.12,.4,kind]
    # Short beads at the intended wall radius and the end stop.
    walls=[line(2.2*np.cos(t),2.2*np.sin(t),z) for t in np.arange(24)*np.pi/12
           for z in np.arange(.1,4.2,.16)]
    bottom=line(0,0,4.7)
    return site,origin,line,walls,bottom


class ProbeTests(unittest.TestCase):
    def test_acute_obtuse_and_inverted_channels(self):
        for tilt in (22,59,123,180):
            site,origin,_,walls,cap=round_bore(tilt)
            record=_socket(np.array(walls+[cap]),site,origin,.12,.2)
            self.assertEqual(record['flags'],[])
            self.assertEqual(record['section_check'],'axial_dowel')
            self.assertEqual(record['missing_cells'],0)
            self.assertGreater(record['min_clearance_mm'],0)

    def test_void_support_choke_floor_and_brim(self):
        s,o,line,walls,cap=round_bore(45)
        def flags(rows):
            return _socket(np.array(rows),s,o,.12,.2)['flags']
        self.assertIn('missing_oblique_wall',flags(walls[len(walls)//4:]+[cap]))
        self.assertIn('missing_or_obstructed_oblique_floor',flags(walls))
        self.assertIn('missing_or_obstructed_oblique_floor',flags(walls+[line(0,0,2.)]))
        self.assertIn('obstructed_oblique_bore',flags(walls+[cap,line(1.9,0,2.)]))
        for kind in (1,2):
            self.assertIn('support_or_brim_in_oblique_bore',flags(walls+[cap,line(0,0,1.,kind)]))

    def test_horizontal_unsupported_and_unregistered_sockets_require_review(self):
        for a in (90,44):
            s,o,_,walls,cap=round_bore(a)
            if a==44:del s.joint['pin_length_mm']
            report=_socket(np.array(walls+[cap]),s,o,.12,.2)
            self.assertIn('non_vertical_socket',report['flags'])


if __name__=='__main__':unittest.main()
