import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "bunko-illustrate" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from bunko_core.cel_style import delta_e2000


class CelStyleTests(unittest.TestCase):
    def test_published_ciede2000_reference_points(self):
        cases = [
            ([50, 2.6772, -79.7751], [50, 0, -82.7485], 2.0425),
            ([50, 3.1571, -77.2803], [50, 0, -82.7485], 2.8615),
            ([50, 0, 0], [50, -1, 2], 2.3669),
            ([50, 2.49, -.001], [50, -2.49, .0009], 7.1792),
            ([50, 2.49, -.001], [50, -2.49, .0011], 7.2195),
        ]
        for a, b, expected in cases:
            self.assertAlmostEqual(float(delta_e2000(a, b)), expected, places=4)
            self.assertAlmostEqual(float(delta_e2000(b, a)), expected, places=4)

    def test_cli_synthetic_colors_alpha_no_dither_and_out_of_gamut(self):
        source = np.array([
            [[160, 130, 100, 255], [180, 150, 120, 255], [200, 170, 140, 255]],
            [[20, 30, 40, 255], [30, 40, 50, 255], [40, 50, 60, 255]],
            [[10, 20, 80, 255], [20, 30, 100, 255], [30, 40, 120, 255]],
            [[12, 13, 14, 255], [12, 13, 14, 255], [12, 13, 14, 255]],
            [[255, 240, 12, 0], [12, 30, 44, 2], [12, 13, 14, 255]],
        ], dtype=np.uint8)
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            ref, roi, profile, output = (d / n for n in ("ref.png", "roi.json", "profile.json", "out.png"))
            Image.fromarray(source).save(ref)
            roi.write_text(json.dumps({k: [0, i, 3, i+1] for i, k in enumerate(
                ("skin", "hair", "uniform", "line"))}), encoding="utf-8")

            def cli(*args):
                return subprocess.run([sys.executable, "-B", str(SCRIPTS / "cel_style_cli.py"),
                                       *map(str, args)], cwd=d, capture_output=True, text=True)

            r = cli("cel-profile", "--reference", ref, "--regions", roi, "--profile-id", "fixture", "--out", profile)
            self.assertEqual(r.returncode, 0, r.stderr)
            wire = json.loads(profile.read_text(encoding="utf-8"))
            self.assertIs(wire["paper_grain"], False)
            self.assertIs(wire["wet_rim"], False)
            self.assertEqual(wire["swatches"]["skin"]["base_hex"], "#B49678")
            r = cli("cel-quantize", "--reference", ref, "--profile", profile, "--out", output)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["max_quantized_delta_e2000"], 0)
            source[4, :2, :3] = 0
            with Image.open(output) as im:
                self.assertTrue(np.array_equal(np.array(im), source))
            source[4, 2] = [0, 255, 0, 255]
            Image.fromarray(source).save(ref)
            blocked = d / "blocked.png"
            r = cli("cel-quantize", "--reference", ref, "--profile", profile, "--out", blocked)
            self.assertEqual(r.returncode, 2)
            self.assertIn("exceeds profile cap", r.stderr)
            self.assertFalse(blocked.exists())
            impossible_profile = d / "impossible.json"
            r = cli("cel-profile", "--reference", ref, "--regions", roi,
                    "--profile-id", "fixture", "--out", impossible_profile)
            self.assertEqual(r.returncode, 2)
            self.assertIn("exceeds profile cap", r.stderr)
            self.assertFalse(impossible_profile.exists())
