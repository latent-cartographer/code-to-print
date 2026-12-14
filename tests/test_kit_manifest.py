"""Portable package checks. No slicer or model dependencies required."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import kit_manifest as kit


class ManifestTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.root = self.work / "kit"
        self.root.mkdir()
        self.manifest = self.root / "manifest.json"
        self.plate = self.save("预览/A/plate_01.3mf", b"plate")
        self.readme = self.save("START.md", "[盘](预览/A/plate_01.3mf)")

    def save(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value.encode() if isinstance(value, str) else value)
        return path

    def test_move_and_verify_every_file(self):
        self.save("预览/A/fit.md", "参考 `plate_01.3mf` 和 [顶层](../../START.md#title)。")
        self.save("预览/A/manifest.json", "{}")
        self.save(".settings", "x")
        self.save("预览/.DS_Store", "ignored")
        result = kit.build(self.root)
        self.assertEqual((result["file_count"], result["local_link_count"], result["markdown_count"]), (5, 3, 2))
        self.assertEqual(result["files"]["预览/A/plate_01.3mf"], {"bytes": 5, "sha256": sha256(b"plate").hexdigest()})
        self.assertEqual(result["total_bytes"], sum((self.root/n).stat().st_size for n in result["files"]))
        self.assertNotIn(str(self.work), self.manifest.read_text())
        moved = shutil.copytree(self.root, self.work/"new")
        (moved/".DS_Store").write_bytes(b"1")
        before = (moved/"manifest.json").read_bytes()
        self.assertEqual(kit.verify(moved), result)
        self.assertEqual(kit.build(moved), result)
        self.assertEqual((moved/"manifest.json").read_bytes(), before)

    def test_links_reference_definitions_titles_anchors_and_examples(self):
        self.save("预览/a (1).png", b"image")
        self.save("report.MD", """
![外观](预览/a%20(1).png?x=1#top "标题")
[图片](<预览/a (1).png>)
[查看][图]
[图]: 预览/a%20%281%29.png
[链接](https://example.org/a(1)) [本节](#here) [邮件](mailto:a@example.com)
[`plate_01.3mf`](预览/A/plate_01.3mf)
```bash
[演示](missing)
`example.3mf`
```
[文件清单](manifest.json) [文件夹](预览/)
""")
        result = kit.build(self.root)
        self.assertEqual(result["local_link_count"], 5)
        self.assertEqual(kit.verify(self.root), result)

    def test_missing_references_and_bad_case_block_publication(self):
        for text in ("[文档](missing.md)", "![图](missing.png)", "[图]: missing.svg",
                     "`plate_03.3mf`", "`Presets/`", "`../Presets/test.json`",
                     "[盘](PLATE_01.3mf)", "[图](plate_01.3mf/../fit.md)",
                     "[图](plate_01.3mf/)", "[缺失](missing"):
            with self.subTest(text=text):
                self.save("预览/A/fit.md", text)
                with self.assertRaisesRegex(ValueError, "fit.md"):
                    kit.build(self.root)
                self.assertFalse(self.manifest.exists())

    def test_reject_escapes_and_nonportable_links(self):
        (self.work/"outside").write_text("outside")
        for path in ("../outside", "%2E%2E%2Foutside", "预览/../../outside", "/tmp/test",
                     "//server/file", "file:///tmp/kit", "C:/temp/test", "C:\\temp\\x", "a%5Cb"):
            with self.subTest(path=path):
                self.save("START.md", f"[盘]({path})")
                with self.assertRaisesRegex(ValueError, "escapes|portable"):
                    kit.build(self.root)

    def test_manifest_cannot_hide_changed_removed_or_extra_files(self):
        old = self.save("results/other.json", "abc")
        kit.build(self.root)
        before = self.manifest.read_bytes()
        old.write_text("xyz")
        with self.assertRaisesRegex(ValueError, "file changed"):
            kit.verify(self.root)
        old.unlink()
        with self.assertRaisesRegex(ValueError, "missing file"):
            kit.verify(self.root)
        old.write_text("abc")
        self.save("results/unlisted.json", "new")
        with self.assertRaisesRegex(ValueError, "unrecorded file"):
            kit.verify(self.root)
        self.assertEqual(self.manifest.read_bytes(), before)

    def test_invalid_or_absent_manifest(self):
        with self.assertRaisesRegex(ValueError, "manifest.json"):
            kit.verify(self.root)
        result = kit.build(self.root)
        result["local_link_count"] = True
        for bad in ("{", "[]", '{"files":{}, "files":{}}', json.dumps(result)):
            self.manifest.write_text(bad)
            with self.assertRaises(ValueError):
                kit.verify(self.root)

    def test_failed_build_preserves_last_inventory(self):
        kit.build(self.root)
        previous = self.manifest.read_bytes()
        self.plate.unlink()
        with self.assertRaisesRegex(ValueError, "missing local target"):
            kit.build(self.root)
        self.assertEqual(self.manifest.read_bytes(), previous)
        with self.assertRaisesRegex(ValueError, "missing local target"):
            kit.verify(self.root)

    def test_reject_file_directory_and_manifest_symlinks(self):
        for name, target in (("dir", self.root/"预览"), ("file", self.readme), ("dangling", self.work/"missing"),
                             (".DS_Store", self.plate), ("manifest.json", self.plate)):
            with self.subTest(name=name):
                link = self.root / name
                link.symlink_to(target)
                with self.assertRaisesRegex(ValueError, "symbolic link"):
                    kit.build(self.root)
                with self.assertRaisesRegex(ValueError, "symbolic link"):
                    kit.verify(self.root)
                link.unlink()
        link = self.work/"linked"
        link.symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            kit.build(link)


if __name__ == "__main__":
    unittest.main()
