from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "bunko-illustrate" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dna_compiler as dc  # noqa: E402


class TestVisualDnaAndDictionary(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.book01_dna = json.loads(
            (PLUGIN_ROOT / "schemas" / "visual_dna.example_book01.json").read_text(encoding="utf-8")
        )
        cls.danbooru = dc.DanbooruDictionary.load_default()

    def test_book01_schema_validation_passes_and_invalid_rejected(self) -> None:
        self.assertEqual(dc.validate_visual_dna(self.book01_dna), [])

        bad = copy.deepcopy(self.book01_dna)
        bad["characters"][0]["palette_hex"]["hair"] = "not-a-hex"
        bad["art_direction"]["negative_tags"] = "blurry"
        errs = dc.validate_visual_dna(bad)
        self.assertTrue(any("#RRGGBB" in e for e in errs))
        self.assertTrue(any("text" in e for e in errs))

    def test_645_bilingual_danbooru_dictionary_translation_and_dedup(self) -> None:
        self.assertGreaterEqual(self.danbooru.entry_count, 644)

        # Direct Chinese, alias, and weighted tag translation
        self.assertEqual(self.danbooru.translate_tag("黑发").en_tag, "black hair")
        self.assertTrue(self.danbooru.translate_tag("黑发").translated)
        self.assertEqual(self.danbooru.translate_tag("杰作").en_tag, "masterpiece")
        self.assertEqual(self.danbooru.translate_tag("流泪").en_tag, "tears")
        self.assertEqual(self.danbooru.translate_tag("(黑发:1.25)").en_tag, "(black hair:1.25)")
        self.assertEqual(self.danbooru.normalize_bare_tag_key("(黑发:+1.1)"), "black hair")

        compiled = self.danbooru.compile_tags(
            ["大师佳作", "masterpiece", "一个女孩"],
            raw_text="黑发，脸红, (长发:1.15), blush",
        )
        self.assertEqual(compiled, ["masterpiece", "1girl", "black hair", "blush", "(long hair:1.15)"])

        # Prefix-first bilingual suggestions
        suggestions = self.danbooru.suggest("马尾", limit=5)
        self.assertGreaterEqual(len(suggestions), 3)
        self.assertEqual(suggestions[0]["en"], "ponytail")

    def test_visual_dna_first_enforces_locked_ref_for_step_b(self) -> None:
        # Step A succeeds when locked_ref_image is null
        sheet = dc.compile_shot_spec(
            self.book01_dna,
            shot_id="char_hayakawa",
            shot_type="character_sheet",
            character_ids=["hayakawa_sumino"],
            style_mode="full_color",
        )
        self.assertIn("character sheet", sheet.positive_prompt)
        self.assertNotIn("multiple views", sheet.negative_tags)

        # Step B blocked when locked_ref_image is null
        with self.assertRaises(dc.VisualDnaFirstError):
            dc.compile_shot_spec(
                self.book01_dna,
                shot_id="vol01_ch01_insert",
                shot_type="insert",
                character_ids=["hayakawa_sumino"],
                scene="后仓台灯下的机械相机",
                style_mode="bunko_mono",
            )

        # Step B succeeds once locked_ref_image is populated
        locked_dna = copy.deepcopy(self.book01_dna)
        locked_dna["characters"][0]["locked_ref_image"] = "assets/illust/refs/hayakawa_sheet.png"
        insert_shot = dc.compile_shot_spec(
            locked_dna,
            shot_id="vol01_ch01_insert",
            shot_type="insert",
            character_ids=["hayakawa_sumino"],
            prop_ids=["silver_halide_slr"],
            scene="黑发，害羞，vintage camera close-up",
            style_mode="bunko_mono",
            ref_weight=0.72,
        )
        self.assertEqual(insert_shot.locked_ref_images, ["assets/illust/refs/hayakawa_sheet.png"])
        self.assertIn("monochrome", insert_shot.positive_prompt)
        self.assertIn("embarrassed", insert_shot.positive_prompt)

    def test_text_art_physical_separation_blocks_text_draw_request(self) -> None:
        with self.assertRaises(dc.TextSeparationViolationError):
            dc.compile_shot_spec(
                self.book01_dna,
                shot_id="bad_cover",
                shot_type="cover",
                character_ids=["hayakawa_sumino"],
                scene="在画面底部绘制汉字书名和作者名",
                style_mode="full_color",
                allow_unlocked_draft=True,
            )

    def test_compile_dna_from_book01_bible(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            book01_dir = Path(td) / "sample-book"
            bible_dir = book01_dir / "bible"
            bible_dir.mkdir(parents=True)
            (bible_dir / "world_and_hooks.md").write_text(
                "# 世界观与核心钩子\n\n"
                "- **正式书名**：《海街摄影部合成样本》\n\n"
                "| 角色 | 身份与定位 | 备注 |\n"
                "| :--- | :--- | :--- |\n"
                "| **角色 B**<br>（角色 B / Serizawa Saku） | 高校 2 年 C 班 · 男主 | 银盐相机修理 |\n"
                "| **角色 A**<br>（角色 A / Hayakawa Sumino） | 高校 2 年 A 班 · 女主 | 摄影委员 |\n"
                "| **角色 C**<br>（角色 C / Kakita Nao） | 美术社一年生 | 校园友人 |\n"
                "| **角色 D**<br>（角色 D / Kunou Shiho） | 学生会学姐 | 社团顾问 |\n",
                encoding="utf-8",
            )
            bootstrapped = dc.compile_dna_from_bible(book01_dir)
            self.assertEqual(dc.validate_visual_dna(bootstrapped), [])
            self.assertEqual(bootstrapped["book_title"], "海街摄影部合成样本")
            ids = {c["id"] for c in bootstrapped["characters"]}
            self.assertTrue({"serizawa_saku", "hayakawa_sumino", "kakita_nao", "kunou_shiho"}.issubset(ids))
            saku = next(c for c in bootstrapped["characters"] if c["id"] == "serizawa_saku")
            self.assertIn("1boy", saku["immutable_identity_tags"])

            # Re-compiling with existing_dna must preserve locked_ref_image and curated outfits
            refreshed = dc.compile_dna_from_bible(book01_dir, existing_dna=self.book01_dna)
            self.assertEqual(dc.validate_visual_dna(refreshed), [])
            sumino = next(c for c in refreshed["characters"] if c["id"] == "hayakawa_sumino")
            self.assertIn("summer_uniform", sumino["outfits"])

    def test_step_c_export_lora_training_pack(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img_dir = root / "refs"
            img_dir.mkdir()
            imgs = []
            for idx in range(3):
                p = img_dir / f"view_{idx}.png"
                Image.new("RGB", (64, 64), (100 + idx * 20, 120, 160)).save(p)
                imgs.append(p)

            out_dir = root / "lora_out"
            precheck = dc.export_lora_training_pack(
                self.book01_dna,
                character_id="hayakawa_sumino",
                image_paths=imgs,
                out_dir=out_dir,
                base_arch="illustrious",
                steps=900,
            )
            self.assertTrue(precheck["requires_human_approval"])
            self.assertEqual(precheck["image_count"], 3)
            yaml_text = (out_dir / "ai_toolkit_config.yaml").read_text(encoding="utf-8")
            self.assertIn("type: sd_trainer", yaml_text)
            self.assertIn("trigger_word:", yaml_text)
            self.assertIn("keep_tokens: 1", yaml_text)
            self.assertTrue((out_dir / "approval_precheck.json").exists())
            self.assertEqual(len(list((out_dir / "dataset").glob("*.txt"))), 3)


if __name__ == "__main__":
    unittest.main()
