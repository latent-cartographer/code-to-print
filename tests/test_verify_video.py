"""Verify the MP4 gate against disposable half-second black-frame fixtures."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import verify_video as gate


class SpecTests(unittest.TestCase):
    def test_defaults_and_rounding(self):
        expected = gate._expected({})
        self.assertEqual((expected["frames"], expected["aspects"]), (540, ["16x9", "9x16"]))
        self.assertEqual(gate._expected({"showcase_video": {"fps": 5, "duration_sec": .5}})["frames"], 3)
        with self.assertRaises(ValueError):
            gate._expected({"showcase_video": {"aspects": ["16x9", "16x9"]}})


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg not installed")
class VideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.source = Path(tmp.name)
        for name, size in (("16x9", "1920x1080"), ("9x16", "1080x1920")):
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
                "-i", "color=c=black:s="+size+":r=12:d=0.5", "-f", "lavfi",
                "-i", "sine=frequency=220:r=48000:d=0.5", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", "-movflags", "+faststart",
                str(cls.source/(name+".mp4")),
            ], check=True, timeout=30)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root/"out"
        self.out.mkdir()
        self.landscape = self.out/"a.mp4"
        shutil.copyfile(self.source/"16x9.mp4", self.landscape)
        self.options = {"fps": 12, "duration_sec": .5, "aspects": ["16x9"]}
        self.spec = {"showcase_video": self.options}

    def test_both_aspects_strictly_decoded(self):
        self.options.pop("aspects")
        shutil.copyfile(self.source/"9x16.mp4", self.out/"b.mp4")
        data = gate.verify_video(self.root, self.spec)
        self.assertEqual(json.loads((self.root/"validation.json").read_text()), data)
        self.assertTrue(data["passed"])
        self.assertEqual(set(data["files"]), {"9x16", "16x9"})
        self.assertNotIn(str(self.root), json.dumps(data))
        for row in data["files"].values():
            self.assertTrue(row["full_decode"])
            self.assertEqual(row["frames"], 6)
            self.assertEqual(row["audio"]["channels"], 2)
            self.assertEqual(row["sha256"], hashlib.sha256((self.root/row["path"]).read_bytes()).hexdigest())

    def test_mismatch_replaces_old_pass(self):
        gate.verify_video(self.root, self.spec)
        for opts, reason in [({"fps": 24}, "frame rate"), ({"duration_sec": 1}, "frames"),
                             ({"aspects": ["9x16"]}, "dimensions"), ({"aspects": ["16x9","9x16"]}, "MP4s")]:
            with self.subTest(opts=opts), self.assertRaisesRegex(ValueError, reason):
                gate.verify_video(self.root, {"showcase_video": {**self.options, **opts}})
            self.assertFalse(json.loads((self.root/"validation.json").read_text())["passed"])

    def test_missing_audio_and_truncated_file(self):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(self.source/"16x9.mp4"),
                        "-c:v", "copy", "-an", str(self.landscape)], check=True, timeout=30)
        with self.assertRaisesRegex(ValueError, "audio track"):
            gate.verify_video(self.root, self.spec)
        self.landscape.write_bytes((self.source/"16x9.mp4").read_bytes()[:-1000])
        with self.assertRaises(ValueError):
            gate.verify_video(self.root, self.spec)

    def test_ffmpeg_incomplete_even_when_probe_looks_valid(self):
        real = gate._command

        def interrupted(args, timeout):
            if args[0] == "ffmpeg":
                return "frame=5\nprogress=end\n"
            return real(args, timeout)

        with patch.object(gate, "_command", interrupted), self.assertRaisesRegex(ValueError, "FFmpeg decode"):
            gate.verify_video(self.root, self.spec)


if __name__ == "__main__":
    unittest.main()
