import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "bunko-illustrate" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from bunko_core.dual_keyframe import compile_dual_keyframe_recipe
from bunko_core.schema import BunkoCompilerError


class DualKeyframeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        for filename, value in (("k1.png", 20), ("k2.png", 60), ("depth.png", 140), ("lineart.png", 220)):
            Image.new("L", (1280, 720), value).save(self.root / filename)
        self.opts = dict(asset_root=self.root, shot_id="cut_001", k1="k1.png", k2="k2.png",
                         depth="depth.png", lineart="lineart.png", frame_count=9)

    def test_cli_emits_review_only_pair_and_verified_guides(self):
        path = self.root / "cut_001.csrecipe.json"
        args = [sys.executable, "-B", str(SCRIPTS / "dual_keyframe_cli.py"), "--asset-root", str(self.root),
                "--shot-id", "cut_001", "--k1", "k1.png", "--k2", "k2.png", "--depth", "depth.png",
                "--lineart", "lineart.png", "--frame-count", "9", "--out", str(path)]
        result = subprocess.run(args, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        raw = path.read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), raw)
        ws = json.loads(raw)["workspace"]
        self.assertEqual(ws["gateMode"], "review_first")
        self.assertEqual(ws["blocks"]["hat_1"]["params"]["gateMode"], "review_first")
        self.assertEqual(ws["blocks"]["hat_1"]["params"]["tier"], "high_1080p")
        params = ws["blocks"]["flf_1"]["params"]
        self.assertEqual([params[key] for key in ["sourceImagePath", "endImagePath",
                                                 "stageDepthGuidePath", "stageLineartGuidePath"]],
                         ["k1.png", "k2.png", "depth.png", "lineart.png"])
        self.assertEqual((params["frameCount"], params["fps"]), (9, 24))
        tile = ws["blocks"]["vae_1"]["params"]
        self.assertEqual([tile[key] for key in ("tileSize", "overlap", "temporalSize", "temporalOverlap")],
                         [512, 64, 64, 8])
        self.assertEqual(subprocess.run(args, cwd=self.root, capture_output=True).returncode, 2)
        self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_rejects_invalid_shape_and_identical_inputs(self):
        for edits in (dict(depth=None), dict(k2="k1.png"), dict(frame_count=12),
                      dict(k2="A directory/frame.png"), dict(motion_prompt="Banana 3")):
            with self.subTest(edits=edits), self.assertRaises(BunkoCompilerError):
                compile_dual_keyframe_recipe(**(self.opts | edits))
        Image.new("RGB", (16, 16)).save(self.root / "lineart.png")
        with self.assertRaises(BunkoCompilerError):
            compile_dual_keyframe_recipe(**self.opts)
        (self.root / "k2.png").write_bytes((self.root / "k1.png").read_bytes())
        with self.assertRaises(BunkoCompilerError):
            compile_dual_keyframe_recipe(**(self.opts | dict(depth=None, lineart=None)))
