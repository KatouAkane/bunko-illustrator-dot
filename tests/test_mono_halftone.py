from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "bunko-illustrate" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import mono_halftone as mh  # noqa: E402


def _create_synthetic_anime_plate(width: int = 320, height: int = 400) -> Image.Image:
    """Create deterministic test image with near-white paper margin, midtone sky/skin, and crisp black ink."""
    arr = np.full((height, width, 3), (245, 244, 240), dtype=np.uint8)
    # Midtone shading band (for halftone screentone verification)
    arr[100:260, 40:280] = (140, 148, 168)
    # Crisp ink black rectangle outline
    arr[100:106, 40:280] = (10, 12, 15)
    arr[254:260, 40:280] = (10, 12, 15)
    arr[100:260, 40:46] = (10, 12, 15)
    arr[100:260, 274:280] = (10, 12, 15)
    return Image.fromarray(arr, mode="RGB")


class TestMonoHalftoneAndTypography(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dna = json.loads(
            (PLUGIN_ROOT / "schemas" / "visual_dna.example_book01.json").read_text(encoding="utf-8")
        )

    def test_bunko_mono_paper_white_purification_ink_and_halftone(self) -> None:
        src = _create_synthetic_anime_plate()

        mono_dots = mh.render_bunko_mono(src, halftone=True, cell_size=6, angle_deg=45.0)
        self.assertEqual(mono_dots.mode, "L")
        self.assertEqual(mono_dots.size, src.size)
        arr = np.asarray(mono_dots)

        # Top paper margin must be purified to exact 255
        self.assertEqual(int(arr[0:60, 0:320].min()), 255)
        # Ink outline must stay pure ink black 0
        self.assertEqual(int(arr[101:105, 60:260].max()), 0)
        # Midtone interior must exhibit genuine halftone screentone modulation (variance > 25)
        midtone = arr[120:240, 60:260].astype(np.float32)
        self.assertGreater(float(midtone.std()), 25.0)

        # Non-halftone mode remains smooth continuous greyscale with purified paper white
        mono_smooth = mh.render_bunko_mono(src, halftone=False)
        arr_smooth = np.asarray(mono_smooth)
        self.assertEqual(int(arr_smooth[0:60, 0:320].min()), 255)
        self.assertLess(float(arr_smooth[120:240, 60:260].astype(np.float32).std()), 5.0)

    def test_dual_mode_produces_identical_framed_color_and_mono(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_path = root / "raw.png"
            _create_synthetic_anime_plate(480, 640).save(src_path)

            res = mh.process_dual_mode(
                src_path,
                root / "vol01_ch01",
                style_mode="dual",
                halftone=True,
                output_format="png",
            )
            color_p = Path(res["outputs"]["color"])
            mono_p = Path(res["outputs"]["mono"])
            self.assertTrue(color_p.exists())
            self.assertTrue(mono_p.exists())

            with Image.open(color_p) as cim, Image.open(mono_p) as mim:
                self.assertEqual(cim.size, mim.size)
                self.assertEqual(cim.mode, "RGB")
                self.assertEqual(mim.mode, "L")

    def test_pillow_character_sheet_card_vector_typography(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw_art = root / "hayakawa_raw.png"
            _create_synthetic_anime_plate(960, 640).save(raw_art)
            out_card = root / "hayakawa_card.jpg"

            mh.compose_character_sheet_card(
                raw_art,
                self.dna,
                character_id="hayakawa_sumino",
                outfit_key="summer_uniform",
                output_path=out_card,
            )
            self.assertTrue(out_card.exists())
            with Image.open(out_card) as card:
                self.assertEqual(card.width, 960)
                self.assertGreater(card.height, 640, "Header + palette footer must extend canvas without covering art")

    def test_clean_rgba_purges_hidden_transparent_rgb_noise_and_dehalos_fringe(self) -> None:
        rng = np.random.default_rng(42)
        arr = rng.integers(0, 256, size=(256, 256, 4), dtype=np.uint8)
        # Most canvas is transparent (alpha <= 2) with high-entropy hidden RGB noise
        arr[:, :, 3] = 0
        arr[0:10, 0:10, 3] = 2
        # Semi-transparent white halo fringe around an opaque subject core
        arr[90:166, 90:166] = (240, 242, 245, 110)
        arr[100:156, 100:156] = (48, 86, 142, 255)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            noisy_png = root / "noisy_rgba.png"
            clean_png = root / "clean_rgba.png"
            Image.fromarray(arr, mode="RGBA").save(noisy_png, format="PNG")

            rc = mh.main(["clean-rgba", "--input", str(noisy_png), "--output", str(clean_png)])
            self.assertEqual(rc, 0)
            self.assertTrue(clean_png.exists())

            before_bytes = noisy_png.stat().st_size
            after_bytes = clean_png.stat().st_size
            self.assertLess(after_bytes, before_bytes * 0.4, "Expected >60% size reduction after zeroing transparent noise")

            with Image.open(clean_png) as out_im:
                out_arr = np.asarray(out_im.convert("RGBA"))
                # Transparent pixels must have exact (0, 0, 0, 0)
                self.assertEqual(int(out_arr[0:50, 0:50].max()), 0)
                # Semi-transparent white halo fringe RGB must be capped <= 168
                self.assertLessEqual(int(out_arr[92, 92, :3].max()), 168)
                self.assertEqual(int(out_arr[92, 92, 3]), 110)
                # Opaque core untouched
                self.assertEqual(tuple(int(v) for v in out_arr[120, 120]), (48, 86, 142, 255))


if __name__ == "__main__":
    unittest.main()
