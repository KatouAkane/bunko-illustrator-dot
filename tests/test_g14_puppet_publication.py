"""G14 defensive publication tests: complete bundle, rejection and I/O cleanup."""
from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "bunko-illustrate" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import puppet_pack_cli as cli


class PuppetPublicationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve(strict=True)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        (self.assets / "layers").mkdir()
        self.out = self.root / "published"
        self.out.mkdir()
        self.result = self.out / "result"
        self.spec = self.root / "input.json"
        self.doc = {
            "schema_version": "1.0", "character_id": "iris", "canvas_size": [16, 16],
            "height_cm": 156.0, "head_pivot_xy": [8, 4],
            "eye_roi": [4, 3, 12, 6], "mouth_roi": [6, 9, 10, 11],
            "body_base_rgba": "layers/body.png",
            "eye_layers": {k: f"layers/eye_{k}.png" for k in ("open", "half", "closed")},
            "mouth_layers": {k: f"layers/mouth_{k}.png" for k in ("closed", "half_a_e", "open_a_o")},
        }
        self.write_doc()
        Image.new("RGBA", (16, 16), (120, 80, 20, 255)).save(self.assets / self.doc["body_base_rgba"])
        for role, size in (("eye_layers", (8, 3)), ("mouth_layers", (4, 2))):
            for i, ref in enumerate(self.doc[role].values()):
                Image.new("RGBA", size, (10 + i, 20, 30, 255)).save(self.assets / ref)

    def write_doc(self):
        self.spec.write_text(json.dumps(self.doc), encoding="utf-8")

    def invoke(self):
        stderr = StringIO()
        with redirect_stderr(stderr):
            status = cli.main([
                "--manifest", str(self.spec), "--asset-root", str(self.assets), "--out-dir", str(self.result),
            ])
        return status, stderr.getvalue()

    def test_complete_publish_then_refuses_to_replace_existing_bundle(self):
        result = self.invoke()
        if not (sys.platform == "linux" or os.name == "nt"):
            self.assertEqual(result[0], 2)
            self.assertEqual(list(self.out.iterdir()), [])
            return
        self.assertEqual(result, (0, ""))
        ready = self.result / "character_puppet_pack.json"
        self.assertEqual(json.loads(ready.read_bytes()), self.doc)
        refs = [self.doc["body_base_rgba"], *self.doc["eye_layers"].values(), *self.doc["mouth_layers"].values()]
        before = {name: (self.result / name).read_bytes() for name in [ready.name, *refs]}
        self.assertEqual(set(p.relative_to(self.result).as_posix()
                             for p in self.result.rglob("*") if p.is_file()), set(before))
        with Image.open(self.result / self.doc["eye_layers"]["open"]) as im:
            self.assertEqual(im.size, (8, 3))
        self.doc["height_cm"] = 170.0
        self.write_doc()
        code, error = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("already exists", error)
        self.assertEqual(before, {name: (self.result / name).read_bytes() for name in before})
        self.assertEqual(list(self.out.iterdir()), [self.result])

    def test_rejects_wrong_spelling_without_staging(self):
        self.doc["body_base_rgba"] = "layers/Body.png"
        self.write_doc()
        status, error = self.invoke()
        self.assertEqual(status, 2)
        if sys.platform == "linux" or os.name == "nt":
            self.assertIn("exactly match", error)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_removes_only_owned_scratch_on_storage_failure(self):
        control = self.out / "keep.txt"
        control.write_text("keep", encoding="utf-8")
        write = cli._write_new
        touched = []

        def interrupt_after_one_file(directory, name, payload):
            write(directory, name, payload)
            touched.append(name)
            raise OSError("synthetic storage failure")

        with patch.object(cli, "_write_new", new=interrupt_after_one_file):
            status, error = self.invoke()
        self.assertEqual(status, 2)
        if sys.platform == "linux" or os.name == "nt":
            self.assertEqual(len(touched), 1)
            self.assertIn("synthetic storage failure", error)
        self.assertEqual(list(self.out.iterdir()), [control])
        self.assertEqual(control.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
