"""Offline viewer data safety and agreement with the V4 preferences parser."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from adaptive_scoring import METRICS, settings
from adaptive_viewer import write_viewer


class AdaptiveViewerTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name)
        self.hostile = "</script><img src=x onerror=alert(1)>"
        cfg = settings()
        cfg.update(step_deg=3, allow_hardware=False, required={"head": "moving"})
        cfg["decisions"] = [dict(child="head", selected="ball-6", candidates=[
            dict(id="bad", type="hinge", status="rejected", reason=self.hostile, score=100),
            dict(id="ball-6", type="ball", status="ok", diameter_mm=6, gravity_nmm=1,
                 metrics=dict.fromkeys(METRICS, 60), ranges_deg={"X": [-10, 10]}),
            dict(id="swivel-5", type="swivel", status="ok", diameter_mm=5, gravity_nmm=1,
                 metrics={**dict.fromkeys(METRICS, 20), "motion": 100}, ranges_deg={"Z": [-90, 90]})
        ])]
        (self.out / "selection.png").write_bytes(b"abc")
        write_viewer({"selection": cfg}, self.out)
        self.html = (self.out / "selection.html").read_text(encoding="utf-8")
        self.payload = re.search(r'application/json">(.+?)</script>', self.html)[1]

    def test_self_contained_inert_data(self):
        self.assertNotIn(self.hostile, self.html)
        self.assertNotIn("innerHTML", self.html)
        self.assertIn("default-src 'none'", self.html)
        data = json.loads(self.payload)
        self.assertEqual(data["diagrams"][0][1], "YWJj")
        self.assertEqual(data["decisions"][0]["candidates"][0]["reason"], self.hostile)

    @unittest.skipUnless(shutil.which("node"), "Node required to exercise the embedded score functions")
    def test_rerank_excludes_rejections_and_preserves_constraints(self):
        script = self.html.split("<script>")[1].split("</script>")[0]
        logic = script[script.index("const keys="):script.index("const $=")]
        probe = """
const w=normalized(data.presets.mobility);
console.log(JSON.stringify([ranked(data.decisions[0],w).map(c=>c.id),
    preferences('mobility',w),normalized(Object.fromEntries(keys.map(k=>[k,0]))) ]));
"""
        result = subprocess.run(["node", "-"], check=True, text=True, capture_output=True,
                                input="const data="+self.payload+";\n"+logic+probe)
        ranked, config, zero = json.loads(result.stdout)
        self.assertEqual(ranked, ["swivel-5", "ball-6"])
        self.assertIsNone(zero)
        path = self.out / "preferences.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        parsed = settings(path=path)
        self.assertEqual(parsed["profile"], "mobility")
        self.assertEqual(parsed["required"], {"head": "moving"})
        self.assertFalse(parsed["allow_hardware"])


if __name__ == "__main__":
    unittest.main()
