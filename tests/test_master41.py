"""V4.1 regression cases using synthetic fixtures only, no private models or slicer."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import manifold3d as md
import numpy as np
import trimesh as tm

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"scripts"), str(ROOT/"tests")]
import master_for_print as master
import master_qc as qc
from master_spec import resolve
from test_auto_assembly import model


def save(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class MasterTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root/"model.stl"
        self.dest = self.root/"kit"
        self.spec = self.root/"spec.json"

    def run_cli(self, *args, failure=None):
        argv = ["master_for_print", str(self.source), "--out-dir", str(self.dest), *map(str, args)]
        with patch.object(sys, "argv", argv), redirect_stdout(StringIO()), redirect_stderr(StringIO()) as err:
            if not failure:
                master.main()
            else:
                with self.assertRaises(SystemExit) as exc:
                    master.main()
                self.assertEqual(exc.exception.code, 2)
                self.assertIn(failure, err.getvalue())
        self.assertFalse(list(self.root.glob(".master-*")))

    def test_foot_audit_unknown_and_threshold(self):
        cube = tm.creation.box([10, 10, 10])
        self.assertIsNone(master.audit_foot_leveling(cube)["level_ok"])
        self.assertTrue(np.array_equal(master.auto_level_feet(cube, 180).vertices, cube.vertices))
        legs = tm.creation.cylinder(5, 50, sections=32)
        mesh = tm.util.concatenate([legs.copy().apply_translation([-10, 0, 25]),
                                    legs.copy().apply_translation([10, 0, 25.238])])
        report = master.audit_foot_leveling(mesh)
        self.assertFalse(report["level_ok"])
        corrected = master.auto_level_feet(mesh, mesh.extents[-1])
        self.assertTrue(master.audit_foot_leveling(corrected)["level_ok"])

    def test_full_path_catches_intermediate_lip_and_only_trims_when_needed(self):
        # A wide flange fits the bottom cavity but hits its narrow opening when lowered.
        box = md.Manifold.cube
        feet = box([6, 6, .45]).translate([-3, -3, 0]) + box([3, 3, 5]).translate([-1.5, -1.5, 0])
        base = box([30, 30, 8]).translate([-15, -15, 0])
        hole = (box([6.5, 6.5, .6]).translate([-3.25, -3.25, 5.8]) +
                box([3.6, 3.6, 3]).translate([-1.8, -1.8, 5.8]))
        updated, metrics = qc.clear_sockets(feet, base-hole, 5.8, 2.2, .25)
        self.assertLess(metrics["before"]["seated_mm3"], qc.SOCKET_EPS)
        self.assertGreater(metrics["before"]["hits"], 0)
        self.assertTrue(metrics["relief_applied"])
        self.assertEqual((metrics["after"]["hits"], metrics["after"]["samples"]), (0, 45))
        self.assertEqual(metrics["missing_floor_mm3"], 0)
        self.assertEqual(len(updated.decompose()), 1)
        same, again = qc.clear_sockets(feet, updated, 5.8, 2.2, .25)
        self.assertIs(updated, same)
        self.assertFalse(again["relief_applied"])
        with self.assertRaisesRegex(ValueError, "supported deck"):
            qc.floor_check(feet, updated - box([1, 1, 6]), 5.8, 2.2, .25)

    def test_oversize_plate_not_published_and_no_base_override(self):
        tm.creation.box([30, 135, 250]).export(self.source)
        self.run_cli("--height", 250, failure="exceeds")
        self.assertFalse(self.dest.exists())
        save(self.spec, dict(display_base=dict(style="none"), geometry=dict(target_height_mm=250)))
        self.run_cli("--spec", self.spec)
        report = read(self.dest/"dfm_report.json")
        self.assertFalse(read(self.dest/"effective_spec.json")["display_base"]["enabled"])
        self.assertEqual(len(report["artifacts"]), 2)
        self.assertEqual(report["geometry_status"], "review_foot_contact")
        self.assertFalse(report["production_ready"])
        self.assertFalse(list(self.dest.glob("*base*")))
        self.run_cli(failure="new output")
        self.assertEqual(report, read(self.dest/"dfm_report.json"))

    def test_socketed_master_readback_and_plate_placement(self):
        mesh = master.manifold_to_trimesh(model())
        mesh.export(self.source)
        save(self.spec, dict(display_base=dict(style="circular_plinth")))
        self.run_cli("--spec",self.spec)
        report = read(self.dest/"dfm_report.json")
        self.assertEqual(report["socket_path"]["readback"]["hits"], 0)
        self.assertEqual(len(report["artifacts"]), 4)
        for name, record in report["artifacts"].items():
            self.assertEqual(record["sha256"], sha256((self.dest/name).read_bytes()).hexdigest())
            self.assertEqual(record["placement_checked"], name.endswith(".3mf"))
            self.assertTrue(record["fits"])
            for part in record["objects"].values():
                self.assertEqual(part["bodies"], 1)
        plate = report["artifacts"]["model_separate_for_painting.3mf"]["objects"]
        self.assertEqual(len(plate), 2)
        self.assertGreaterEqual(min(p["bounds_mm"][0][1] for p in plate.values()), 1)

    def test_multi_solid_and_overlapping_export_rejected(self):
        cube = tm.creation.box([10,10,10]).apply_translation([30,30,5])
        multi = tm.util.concatenate([cube,cube.copy().apply_translation([20,0,0])])
        multi.export(self.source)
        with self.assertRaisesRegex(ValueError, "closed solid"):
            qc.check_artifact(self.source, {"bad":(multi, 0)}, [256]*3)
        plate = self.root/"bad.3mf"
        scene = tm.Scene()
        for name in ("a","b"):
            scene.add_geometry(cube.copy(),node_name=name,geom_name=name)
        scene.export(plate)
        with self.assertRaisesRegex(ValueError,"overlapping"):
            qc.check_artifact(plate, {n:(cube,0) for n in ("a","b")}, [256]*3)

    def test_bad_specs_fail_before_export(self):
        tm.creation.box().export(self.source)
        self.run_cli("--spec", self.spec, failure="file not found")
        self.run_cli("--height",0,failure="target_height_mm")
        self.run_cli("--spec", save(self.spec, {"geometry":{"target_hieght_mm":120}}), failure="unknown field")
        self.run_cli("--spec", save(self.spec, {"printer":{"nozzle_mm":True}}), failure="invalid")
        self.spec.write_text('{"geometry":{}, "geometry":{}}')
        self.run_cli("--spec",self.spec,failure="duplicate field")
        save(self.spec, dict(printer=dict(nozzle_mm=.2)))
        prefs = save(self.root/"pref.json", dict(nozzle_mm=.4))
        self.run_cli("--spec",self.spec,"--assembly-adaptive","--preferences",prefs,failure="conflict")
        self.assertFalse(self.dest.exists())

    def test_adaptive_transfer_and_selected_preset(self):
        master.manifold_to_trimesh(model()).export(self.source)
        save(self.spec, dict(printer=dict(nozzle_mm=.2), geometry=dict(pla_density_g_per_cm3=1.29)))
        prefs = save(self.root/"prefs.json", dict(profile="mobility",allow_hardware=False))
        self.run_cli("--spec",self.spec,"--assembly-adaptive","--preferences",prefs,"--base-style","none",
                     "--pose", save(self.root/"pose.json", {"head":{"Z":5}}))
        sel = read(self.dest/"assembly/selection.json")
        self.assertEqual((sel["nozzle_mm"],sel["density_g_cm3"],sel["allow_hardware"]), (.2,1.29,False))
        self.assertEqual(sel["process"]["layer_height_mm"],.06)
        preset, = (self.dest/"slicer_presets").glob("*.json")
        self.assertIn("02mm",preset.name)
        self.assertEqual(sel["process"]["profile_sha256"], sha256(preset.read_bytes()).hexdigest())
        self.assertEqual(read(self.dest/"assembly/motion_report.json")["pose"]["angles_deg"]["head"]["Z"],5)
        self.assertEqual(read(self.dest/"dfm_report.json")["recommended_bambu_studio_settings"]["layer_height_mm"],.06)

    def test_missing_preset_does_not_substitute_and_cli_overrides(self):
        save(self.spec, dict(printer=dict(nozzle_mm=.6),display_base=dict(style="none")))
        data, prefs, profile = resolve(master.DEFAULT_SPEC,master.TEMPLATES_DIR,self.spec,
                                       height=152,style="circular")
        self.assertIsNone(profile)
        self.assertEqual(data["geometry"]["target_height_mm"],152)
        self.assertTrue(data["display_base"]["enabled"])
        self.assertEqual(data["display_base"]["style"],"circular_plinth")
        self.assertEqual(prefs["nozzle_mm"], .6)
        self.assertEqual(data["bambu_studio_recommended"], {})

    def test_failed_motion_is_not_partially_published(self):
        master.manifold_to_trimesh(model()).export(self.source)
        pose = save(self.root/"bad.json", {"missing_joint":{"Z":18}})
        self.run_cli("--assembly-adaptive","--pose",pose,"--base-style","none", failure="pose")
        self.assertFalse(self.dest.exists())


class TurnaroundTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "sheet.png"
        self.dest = self.root / "turnaround"

    def split(self, pixels, layout="auto"):
        from PIL import Image
        from prep_and_split import split_turnaround
        Image.fromarray(pixels).save(self.source)
        with redirect_stdout(StringIO()):
            return split_turnaround(self.source, self.dest, layout=layout, canvas_size=256)

    def test_blank_missing_extra_and_repeated_views_require_review(self):
        # The v4 review fixture yielded four files even for three subjects.
        for count in (0, 3, 4, 5):
            sheet = np.full((400, 1000, 3), 255, dtype=np.uint8)
            for i in range(count):
                sheet[40:351, 30+190*i:131+190*i] = 0
            with self.subTest(count=count):
                message = "duplicate" if count == 4 else f"found {count}"
                with self.assertRaisesRegex(ValueError, message):
                    self.split(sheet)
                self.assertFalse(self.dest.exists())

    def test_thin_clipped_tip_and_near_duplicate_do_not_export(self):
        sheet = np.full((130, 400, 3), 255, dtype=np.uint8)
        for i in range(4):
            sheet[15:120, 20+100*i:85+100*i] = 25*i
        sheet[:15, 42] = 0
        with self.assertRaisesRegex(ValueError, "boundary"):
            self.split(sheet)
        sheet[:15, 42] = 255
        sheet[15:120, 320:385] = 1
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.split(sheet)
        self.assertFalse(self.dest.exists())

    def test_grid_with_four_subjects_and_blank_cell_rejected(self):
        sheet = np.full((240, 240, 3), 255, dtype=np.uint8)
        for i, (x, y) in enumerate(((10, 10), (70, 10), (10, 130), (130, 130))):
            sheet[y:y+70, x:x+35] = 25*i
        with self.assertRaisesRegex(ValueError, "blank"):
            self.split(sheet, "grid2x2")
        sheet[10:80, 70:105] = 255
        sheet[10:80, 115:150] = 25
        with self.assertRaisesRegex(ValueError, "boundary"):
            self.split(sheet, "grid2x2")
        self.assertFalse(self.dest.exists())

    def test_row_and_wide_grid_preserve_order_and_baseline(self):
        from PIL import Image
        for rows, cols, layout in ((1, 4, "row4"), (2, 2, "grid2x2")):
            with self.subTest(layout=layout):
                self.dest = self.root / layout
                pixels = np.zeros((100*rows, 200*cols, 4), dtype=np.uint8)
                for i in range(4):
                    y, x = divmod(i, cols)
                    pixels[100*y+15+i:100*y+92, 200*x+80:200*x+120] = [40*i]*3+[255]
                files = self.split(pixels)
                report = read(self.dest/"views_qa.json")
                self.assertEqual(report["status"], "pending_visual_review")
                self.assertEqual(report["layout"], layout)
                self.assertEqual(report["source_sha256"], sha256(self.source.read_bytes()).hexdigest())
                self.assertEqual(len(files), 4)
                for i, file in enumerate(files):
                    with Image.open(file) as img:
                        self.assertEqual(img.getpixel((128, 180)), (40*i,)*3)
                        last = np.where(np.asarray(img)[:, :, 0] < 235)[0].max()
                        self.assertEqual(last, report["baseline_y_px"]-1)
                    self.assertEqual(report["views"][i]["sha256"], sha256(file.read_bytes()).hexdigest())
                with self.assertRaisesRegex(ValueError, "Existing views"):
                    self.split(pixels)
