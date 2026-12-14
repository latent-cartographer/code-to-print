"""Plate readback against synthesized uncut, fixed and V4 moving kits."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import trimesh as tm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from plate_audit import audit_kit
from split_for_print import run, save_plates


def save(path, data):
    path.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class PlateAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = root = Path(tmp.name)
        source = root/"block.stl"
        tm.creation.box([14,14,44]).export(source)
        cut = dict(parent="body", child="head", normal=[0.,0.,1.], origin_mm=[0.,0.,0.], x_axis=[1.,0.,0.])
        fixed = dict(cut, joints=[dict(type="d_peg", diameter_mm=3., depth_mm=3.)])
        moving = dict(cut, joints=[dict(type="ball", options=dict(diameter_mm=6.))])
        save(root/"fixed.json", dict(version=1, cuts=[fixed], print_rotations_deg={"body":[90,0,0]}))
        save(root/"moving.json", dict(version=4, cuts=[moving]))
        run(source, root/"fixed.json", root/"F")
        run(source, root/"moving.json", root/"A", step=5)
        u = root/"U"
        u.mkdir()
        tm.creation.box([15,15,40]).apply_translation([0,0,20]).export(u/"body.stl")
        shift = np.array([128.,128.,0.])
        save_plates({"body":tm.load_mesh(u/"body.stl")}, {"body": (1,shift)}, u)
        part = dict(model_to_stl=np.eye(4).tolist(), stl_to_plate_mm=shift.tolist(), plate=1)
        save(u/"assembly.json", dict(version=1, parts={"body":part}, cuts=[], assembly_order=[],
             source_sha256=sha256((u/"body.stl").read_bytes()).hexdigest(), build_volume_mm=[256]*3))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def copy(self, source="A"):
        return shutil.copytree(self.base/source, self.work/source)

    def test_read_only_main_generic_local_and_fixed_uncut(self):
        for name, count, plates in [("A",6,3), ("F",2,1), ("U",1,1)]:
            with self.subTest(name=name):
                kit = self.copy(name)
                before = {p:p.stat().st_mtime_ns for p in kit.rglob("*")}
                result = audit_kit(kit)
                self.assertEqual(result["status"], "pass")
                self.assertEqual((result["part_count"],result["plate_count"]), (count,plates))
                self.assertEqual(sum(len(p["parts"]) for p in result["plates"]), count)
                self.assertNotIn(str(self.work), json.dumps(result, allow_nan=False))
                self.assertEqual(before, {p:p.stat().st_mtime_ns for p in kit.rglob("*")})

    def test_mixed_plan_rotations_connectors_and_positions(self):
        kit = self.copy("F")
        plan = read(kit/"plan.json")
        plan["print_rotations_deg"]["body"] = [0., 0., 0.]
        save(kit/"plan.json", plan)
        with self.assertRaisesRegex(ValueError, "rotation"):
            audit_kit(kit)
        plan["print_rotations_deg"]["body"] = [90,0,0]
        plan["cuts"][0]["joints"][0]["depth_mm"] += .1
        save(kit/"plan.json", plan)
        with self.assertRaisesRegex(ValueError, "depth_mm"):
            audit_kit(kit)
        shutil.copy(self.base/"F/plan.json", kit)
        assembly = read(kit/"assembly.json")
        assembly["parts"]["head"]["stl_to_plate_mm"][0] += .2
        save(kit/"assembly.json", assembly)
        with self.assertRaisesRegex(ValueError, "placement"):
            audit_kit(kit)

    def test_extra_missing_and_corrupt_files(self):
        kit = self.copy()
        for changed in ("fit/plate_01.3mf", "local_fit/plate_01.3mf", "plate_01.3mf", "head.stl"):
            with self.subTest(changed=changed):
                (kit/changed).write_bytes(b"damaged")
                with self.assertRaises(ValueError):
                    audit_kit(kit)
                shutil.copy(self.base/"A"/changed, kit/changed)
        shutil.copy(kit/"body.stl", kit/"fit/old.stl")
        with self.assertRaisesRegex(ValueError, "unexpected or missing"):
            audit_kit(kit)
        shutil.rmtree(kit/"fit")
        with self.assertRaises(ValueError):
            audit_kit(kit)

    def test_wrong_mesh_even_with_unchanged_bounds_and_volume(self):
        kit = self.copy("F")
        mesh = tm.load_mesh(kit/"body.stl")
        mesh.apply_transform(tm.transformations.rotation_matrix(np.pi,[0.,0.,1.]))
        mesh.export(kit/"body.stl")
        with self.assertRaisesRegex(ValueError, "3MF geometry differs"):
            audit_kit(kit)

    def test_local_source_and_generic_sample_mismatch(self):
        kit = self.copy()
        witness = next((kit/"fit").glob("*_body.stl"))
        shutil.copy(next((kit/"fit").glob("*_tip.stl")), witness)
        with self.assertRaisesRegex(ValueError, "sample SHA-256"):
            audit_kit(kit)
        shutil.copy(self.base/"A/fit"/witness.name, witness)
        physical = read(kit/"physical_review.json")
        parts = physical["local_fit"]["pairs"][0]["parts"]
        next(iter(parts.values()))["source_stl_sha256"] = "a"*64
        save(kit/"physical_review.json", physical)
        with self.assertRaisesRegex(ValueError, "local fit source"):
            audit_kit(kit)

    def test_bed_limits_in_every_direction_and_world_elevation(self):
        kit = self.copy("U")
        a = read(kit/"assembly.json")
        for axis in range(3):
            with self.subTest(axis=axis):
                a["build_volume_mm"] = [256]*3
                a["build_volume_mm"][axis] = 20
                save(kit/"assembly.json", a)
                with self.assertRaisesRegex(ValueError, "outside bed"):
                    audit_kit(kit)
        a["build_volume_mm"] = [256]*3
        a["parts"]["body"]["stl_to_plate_mm"] = [128.,128.,1.]
        save(kit/"assembly.json", a)
        save_plates({"body":tm.load_mesh(kit/"body.stl")}, {"body": (1,np.array([128.,128.,1.]))}, kit)
        with self.assertRaisesRegex(ValueError, "Z=0"):
            audit_kit(kit)

    def test_inconsistent_overlap_even_when_assembly_matches_plate(self):
        kit = self.copy("F")
        a = read(kit/"assembly.json")
        shift = np.array([60.,60.,0.])
        meshes = {name:tm.load_mesh(kit/f"{name}.stl") for name in a["parts"]}
        for part in a["parts"].values():
            part["stl_to_plate_mm"] = shift.tolist()
        save(kit/"assembly.json", a)
        save_plates(meshes, {name:(1,shift) for name in meshes}, kit)
        with self.assertRaisesRegex(ValueError, "footprints overlap"):
            audit_kit(kit)


if __name__ == "__main__":
    unittest.main()
