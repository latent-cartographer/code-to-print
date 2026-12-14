"""Regression coverage for the physical print record and the three formal comparisons."""
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import cleanup_log as log


class CleanupLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = {"source_sha256": "a"*64, "plates": {}}
        for key in "ABCDE":
            self.add(key, "main", f"kits/{key}/plate_01.3mf")
        self.add("B", "main", "kits/B/plate_02.3mf")
        self.add("B", "fit", "kits/B/fit/plate_01.3mf")
        self.add("D", "local_fit", "kits/D/local_fit/plate_01.3mf")
        self.add("master", "main", "master/merged.3mf")
        self.add("master", "main", "master/separate.3mf")
        (self.root/"comparison.json").write_text(json.dumps(self.data))
        self.csv = log.write_log(self.root, self.data)
        self.rows = self.read()

    def add(self, key, kind, path):
        plate = self.root/path
        plate.parent.mkdir(parents=True, exist_ok=True)
        content = path.encode()
        plate.write_bytes(content)
        self.data["plates"].setdefault(key, []).append(dict(
            plate=path, kind=kind, sha256=hashlib.sha256(content).hexdigest(), grams=999, seconds=888))

    def read(self):
        with self.csv.open(encoding="utf-8-sig", newline="") as fp:
            return list(csv.DictReader(fp))

    def write(self):
        with self.csv.open("w", encoding="utf-8-sig", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=log.HEADERS.values())
            writer.writeheader()
            writer.writerows(self.rows)

    def measured(self):
        # Two B plates. Deliberately large trial values must never affect B-D.
        main = {"A":4, "B":5, "C":6, "D":9, "E":1}
        for row in self.rows:
            minutes = 100
            if row[log.HEADERS["kind"]] == "正式件":
                minutes = main.get(row[log.HEADERS["design"]], 100)
                if row[log.HEADERS["plate"]] == "kits/B/plate_02.3mf":
                    minutes = 2
            row.update({log.HEADERS[k]: v for k, v in dict(
                cleanup_minutes=minutes, grams=minutes+1, print_minutes=2*minutes, difficulty=3,
                adhesion="良好", fit="通过", notes="PLA, 0.16 mm\n备注").items()})
        self.write()

    def test_blank_never_imports_slicer_estimates(self):
        self.assertEqual(len(self.rows), 10)
        self.assertEqual(self.rows[2][log.HEADERS["plate_no"]], "2")
        self.assertFalse(self.rows[0][log.HEADERS["grams"]])
        report = log.summarize(self.root, self.data)
        self.assertNotIn("master", report["main"])
        self.assertEqual(set(report["pairs"]), {"B-D", "A-C", "A-E"})
        for item in report["pairs"].values():
            self.assertEqual(item["status"], "pending")
            self.assertTrue(all(v is None for v in item["delta"].values()))

    def test_real_deltas_exclude_samples_preserve_notes_and_order(self):
        self.measured()
        self.rows.reverse()
        self.write()
        old = self.csv.read_bytes()
        self.assertEqual(self.csv, log.write_log(self.root, self.data))
        self.assertEqual(self.csv.read_bytes(), old)
        pairs = log.summarize(self.root, self.data)["pairs"]
        self.assertEqual(pairs["B-D"]["status"], "recorded")
        self.assertEqual(pairs["B-D"]["delta"], dict(cleanup_minutes=-2, grams=-1, print_minutes=-4))
        self.assertEqual(pairs["A-C"]["delta"]["cleanup_minutes"], -2)
        self.assertEqual(pairs["A-E"]["delta"]["cleanup_minutes"], 3)

    def test_partial_measurements_keep_zero_distinct_from_missing(self):
        self.measured()
        self.rows[2][log.HEADERS["cleanup_minutes"]] = ""
        self.rows[0][log.HEADERS["cleanup_minutes"]] = "0"
        self.rows[0][log.HEADERS["fit"]] = "偏松"
        self.write()
        report = log.summarize(self.root, self.data)
        self.assertIsNone(report["main"]["B"]["cleanup_minutes"])
        self.assertEqual(report["pairs"]["B-D"]["status"], "pending")
        self.assertIsNone(report["pairs"]["B-D"]["delta"]["cleanup_minutes"])
        self.assertEqual(report["pairs"]["A-E"]["status"], "review")
        self.assertEqual(report["pairs"]["A-E"]["delta"]["cleanup_minutes"], -1)

    def test_stale_plate_and_forged_missing_or_duplicate_row(self):
        first = self.rows[0].copy()
        self.rows[0][log.HEADERS["sha256"]] = "0"*64
        self.write()
        before = self.csv.read_bytes()
        with self.assertRaisesRegex(ValueError, "SHA256"):
            log.write_log(self.root, self.data)
        self.assertEqual(before, self.csv.read_bytes())
        self.rows.pop(0)
        self.write()
        with self.assertRaisesRegex(ValueError, "缺少"):
            log.summarize(self.root, self.data)
        self.rows.extend([first, first])
        self.write()
        with self.assertRaisesRegex(ValueError, "重复"):
            log.summarize(self.root, self.data)
        (self.root/first[log.HEADERS["plate"]]).write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "comparison.json"):
            log.summarize(self.root, self.data)

    def test_invalid_observations(self):
        for field, value in (("difficulty", "6"), ("adhesion", "ok"), ("fit", "通过?"),
                             ("print_minutes", "0"), ("cleanup_minutes", "-1"),
                             ("grams", "NaN"), ("grams", "inf"), ("grams", "5g")):
            with self.subTest(field=field, value=value):
                self.rows[0][log.HEADERS[field]] = value
                self.write()
                with self.assertRaisesRegex(ValueError, "填写有误"):
                    log.summarize(self.root, self.data)
                self.rows[0][log.HEADERS[field]] = ""

    def test_cli_external_copy_and_no_report_overwrite(self):
        alt = self.root/"实填.csv"
        output = self.root/"汇总.json"
        cmd = [sys.executable, "-B", log.__file__, str(self.root), "--csv", str(alt),
               "--init", "-o", str(output)]
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        self.assertIn("pending", result.stdout)
        self.assertEqual(alt.read_bytes(), self.csv.read_bytes())
        output.write_text("keep")
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.assertEqual(output.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
