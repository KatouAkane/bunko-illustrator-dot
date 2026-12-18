from io import BytesIO
import itertools
from pathlib import Path
import sys
import unittest

import numpy as np
from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "bunko-illustrate" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from bunko_core.puppet_pack import compile_assets


def png(a):
    f = BytesIO()
    Image.fromarray(a).save(f, format="PNG")
    return f.getvalue()


class PuppetPackTests(unittest.TestCase):
    def fixture(self):
        doc = {
            "schema_version": "1.0", "character_id": "fixture", "canvas_size": [16, 16],
            "height_cm": 156.0, "head_pivot_xy": [4, 2],
            "eye_roi": [2, 2, 6, 4], "mouth_roi": [3, 5, 6, 7],
            "body_base_rgba": "layers/body.png",
            "eye_layers": {k: f"layers/eye_{k}.png" for k in ("open", "half", "closed")},
            "mouth_layers": {k: f"layers/mouth_{k}.png" for k in ("closed", "half_a_e", "open_a_o")},
        }
        source = np.full((16, 16, 4), [200, 88, 44, 2], dtype=np.uint8)
        assets = {doc["body_base_rgba"]: png(source)}
        for group, box in (("eye_layers", doc["eye_roi"]), ("mouth_layers", doc["mouth_roi"])):
            x, y, x2, y2 = box
            for i, ref in enumerate(doc[group].values()):
                a = source.copy()
                a[y:y2, x:x2] = [i + 60, 30, 40, 255]
                assets[ref] = png(a)
        return doc, assets

    def test_nine_pairs_anchor_exactly_and_transparent_rgb_is_zero(self):
        doc, assets = self.fixture()
        rendered = compile_assets(doc, assets)
        with Image.open(BytesIO(rendered[doc["body_base_rgba"]])) as im:
            self.assertEqual(im.getpixel((0, 0)), (0, 0, 0, 2))
        sheets = set()
        for eye, mouth in itertools.product(doc["eye_layers"].values(), doc["mouth_layers"].values()):
            combined = Image.new("RGBA", (16, 16))
            for ref, roi in ((eye, doc["eye_roi"]), (mouth, doc["mouth_roi"])):
                with Image.open(BytesIO(rendered[ref])) as im:
                    self.assertEqual(im.size, (roi[2] - roi[0], roi[3] - roi[1]))
                    combined.alpha_composite(im, dest=tuple(roi[:2]))
            self.assertEqual(combined.getbbox(), (2, 2, 6, 7))
            sheets.add(combined.tobytes())
        self.assertEqual(len(sheets), 9)

    def test_invalid_geometry_is_rejected_before_compilation(self):
        doc, assets = self.fixture()
        doc["mouth_roi"] = [1, 1, 5, 3]
        with self.assertRaisesRegex(ValueError, "must not overlap"):
            compile_assets(doc, assets)

    def test_rejects_shapes_outside_the_cross_repo_consumer_subset(self):
        cases = (("character_id", "Haruka Aki"), ("canvas_size", [4096, 720]),
                 ("canvas_size", [8, 10]), ("height_cm", 2.0))
        for key, value in cases:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                doc, assets = self.fixture()
                doc[key] = value
                compile_assets(doc, assets)

    def test_difference_must_fit_declared_patch(self):
        doc, assets = self.fixture()
        wrong_size = np.zeros((4, 4, 4), dtype=np.uint8)
        assets[doc["eye_layers"]["open"]] = png(wrong_size)
        with self.assertRaisesRegex(ValueError, "declared bounds"):
            compile_assets(doc, assets)
