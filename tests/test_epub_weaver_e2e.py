from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "bunko-illustrate" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import epub_weaver as ew  # noqa: E402
import mono_halftone as mh  # noqa: E402

_EXT_NOVEL_WS = os.environ.get("BUNKO_EXTERNAL_NOVEL_WORKSPACE", "").strip()
NOVEL_WORKSPACE = Path(_EXT_NOVEL_WS) if _EXT_NOVEL_WS else Path("__external_novel_workspace_not_configured__")
REAL_BOOK01_DIR = NOVEL_WORKSPACE / "projects" / "sample-book"
REAL_PUBLISHER = NOVEL_WORKSPACE / ".agents" / "skills" / "novel-master-writer" / "scripts" / "volume_publisher.py"


def _copy_book01_to_temp_workspace(tmp_root: Path) -> tuple[Path, Path]:
    """Create an isolated non-mutating copy of sample-book drafts, manifest, and volume_publisher.py."""
    book_dst = tmp_root / "projects" / "sample-book"
    shutil.copytree(REAL_BOOK01_DIR / "drafts", book_dst / "drafts")
    (book_dst / "volumes").mkdir(parents=True, exist_ok=True)
    (book_dst / "release" / "vol01").mkdir(parents=True, exist_ok=True)

    manifest_src = json.loads((REAL_BOOK01_DIR / "publish_vol01.json").read_text(encoding="utf-8"))
    manifest_src.pop("workspace_root", None)
    manifest_dst = book_dst / "publish_vol01.json"
    manifest_dst.write_text(json.dumps(manifest_src, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    pub_dst = tmp_root / ".agents" / "skills" / "novel-master-writer" / "scripts" / "volume_publisher.py"
    pub_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REAL_PUBLISHER, pub_dst)
    return manifest_dst, pub_dst


class TestEpubWeaverAndPublisherE2E(unittest.TestCase):
    def test_weave_manifest_and_anchor_verification_self_contained(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_ws = Path(td)
            book_dir = tmp_ws / "projects" / "book-demo"
            drafts_dir = book_dir / "drafts"
            illust_dir = book_dir / "assets" / "illust" / "vol01"
            drafts_dir.mkdir(parents=True)
            illust_dir.mkdir(parents=True)

            (drafts_dir / "ch01.md").write_text(
                "# 第一章 雨檐下的银盐快门\n\n“别碰——一格九十一块六！”\n\n她把淋湿的镜头盖扣回掌心。\n",
                encoding="utf-8",
            )
            (drafts_dir / "ch02.md").write_text(
                "# 第二章 防波堤的逆光\n\n旧标头逆光容易起灰雾。换这支试吧。\n",
                encoding="utf-8",
            )
            manifest_path = book_dir / "publish_vol01.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "title": "潮路样本",
                        "volume_label": "第一卷",
                        "chapter_files": [
                            "projects/book-demo/drafts/ch01.md",
                            "projects/book-demo/drafts/ch02.md",
                        ],
                        "toc_rows": ["第一章", "第二章"],
                        "cover": {},
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

            raw_src = tmp_ws / "outside_staging_cover.png"
            Image.new("RGB", (320, 420), (48, 68, 96)).save(raw_src)
            staged_rel = ew.stage_asset_into_volume(
                raw_src, base_dir=tmp_ws, book_id="book-demo", vol_tag="vol01", target_name="cover_art.png"
            )
            self.assertEqual(staged_rel, "projects/book-demo/assets/illust/vol01/cover_art.png")

            mono_p = illust_dir / "ins01_mono.jpg"
            color_p = illust_dir / "ins01_color.jpg"
            Image.new("L", (320, 420), 220).save(mono_p, format="JPEG")
            Image.new("RGB", (320, 420), (180, 190, 210)).save(color_p, format="JPEG")

            with self.assertRaises(ew.WeaverVerificationError):
                ew.weave_manifest(
                    manifest_path,
                    inserts=[{"unit_index": 1, "after_match": "不存在的锚点台词XYZ", "src_mono": str(mono_p)}],
                    dry_run=True,
                )

            updated = ew.weave_manifest(
                manifest_path,
                cover_art_path=tmp_ws / staged_rel,
                inserts=[
                    {
                        "unit_index": 1,
                        "after_match": "一格九十一块六",
                        "src_mono": str(mono_p),
                        "src_color": str(color_p),
                        "caption": "第一章插图",
                    }
                ],
                replace_lists=True,
            )
            self.assertEqual(updated["toc_rows"], ["第一章", "第二章"])
            self.assertEqual(updated["cover"]["art_path"], "projects/book-demo/assets/illust/vol01/cover_art.png")
            self.assertEqual(len(updated["illustrations"]["inserts"]), 1)

    def test_weave_and_verify_real_book01_copy_with_volume_publisher(self) -> None:
        if not (REAL_BOOK01_DIR / "publish_vol01.json").exists() or not REAL_PUBLISHER.exists():
            self.skipTest("External novel workspace sample-book or volume_publisher.py not available")

        with tempfile.TemporaryDirectory() as td:
            tmp_ws = Path(td)
            manifest_path, pub_script = _copy_book01_to_temp_workspace(tmp_ws)
            illust_dir = tmp_ws / "projects" / "sample-book" / "assets" / "illust" / "vol01"
            illust_dir.mkdir(parents=True, exist_ok=True)

            # Generate realistic cover art, frontispiece, character sheet card, and 3 dual-mode chapter inserts
            cover_art = illust_dir / "cover_art.png"
            Image.new("RGB", (960, 1280), (42, 62, 92)).save(cover_art)

            front_img = illust_dir / "frontispiece_01.jpg"
            Image.new("RGB", (1280, 896), (220, 185, 130)).save(front_img, format="JPEG", quality=92)

            dna = json.loads(
                (PLUGIN_ROOT / "schemas" / "visual_dna.example_book01.json").read_text(encoding="utf-8")
            )
            raw_sheet = tmp_ws / "raw_sheet.png"
            Image.new("RGB", (640, 480), (242, 240, 236)).save(raw_sheet)
            char_card = illust_dir / "charsheet_hayakawa.jpg"
            mh.compose_character_sheet_card(
                raw_sheet, dna, character_id="hayakawa_sumino", outfit_key="summer_uniform", output_path=char_card
            )

            manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            units = ew.extract_volume_units(tmp_ws, manifest_data.get("chapter_files", []))
            candidate_anchors: list[tuple[int, str]] = []
            for u_idx, _u_title, u_lines in units:
                prose_lines = [ln for ln in u_lines if ln and ln != "***" and not ln.startswith("#") and len(ln) >= 6]
                if prose_lines:
                    candidate_anchors.append((u_idx, prose_lines[0][:18]))
                if len(candidate_anchors) >= 3:
                    break
            if not candidate_anchors:
                self.skipTest("No prose lines found in external sample-book chapter_files")

            woven_inserts = []
            for idx_num, (unit_idx, anchor) in enumerate(candidate_anchors, 1):
                stem = f"vol01_ins_{idx_num:02d}"
                raw_ins = tmp_ws / f"{stem}_raw.png"
                Image.new("RGB", (320, 420), (150, 155, 170)).save(raw_ins)
                pp = mh.process_dual_mode(raw_ins, illust_dir / stem, style_mode="dual", halftone=True)
                woven_inserts.append(
                    {
                        "unit_index": unit_idx,
                        "after_match": anchor,
                        "src_mono": pp["outputs"]["mono"],
                        "src_color": pp["outputs"]["color"],
                        "caption": f"测试插图 {idx_num}",
                    }
                )

            # Negative anchor check must fail cleanly before writing
            with self.assertRaises(ew.WeaverVerificationError):
                ew.weave_manifest(
                    manifest_path,
                    inserts=[
                        {
                            "unit_index": candidate_anchors[0][0],
                            "after_match": "绝不可能存在于第一章的虚构台词锚点XYZ",
                            "src_mono": woven_inserts[0]["src_mono"],
                            "caption": "invalid",
                        }
                    ],
                    dry_run=True,
                )

            # Real incremental weave
            before = json.loads(manifest_path.read_text(encoding="utf-8"))
            updated = ew.weave_manifest(
                manifest_path,
                cover_art_path=cover_art,
                frontispiece=[{"src": front_img, "caption": "卷首彩插合成示例"}],
                character_sheets=[{"src": char_card, "caption": "主角原画设定卡示例"}],
                inserts=woven_inserts,
                replace_lists=True,
            )

            # Sibling manifest fields preserved untouched
            self.assertEqual(
                {k: v for k, v in updated.items() if k not in ("cover", "illustrations")},
                {k: v for k, v in before.items() if k not in ("cover", "illustrations")},
            )
            self.assertEqual(updated["cover"]["art_path"], "projects/sample-book/assets/illust/vol01/cover_art.png")

            # Run real volume_publisher.py end-to-end (compile + release + verify) in mono mode
            proc = ew.invoke_volume_publisher(
                manifest_path,
                action="all",
                illust_mode="mono",
                publisher_script=pub_script,
            )
            self.assertEqual(proc.returncode, 0, f"volume_publisher failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            self.assertIn("[VERIFY PASS]", proc.stdout)

            epub_path = tmp_ws / "projects" / "sample-book" / "release" / "vol01" / f"{updated['title']}_{updated['volume_label']}.epub"
            self.assertTrue(epub_path.exists())
            self.assertEqual(len(updated["illustrations"]["character_sheets"]), 1)
            with zipfile.ZipFile(epub_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("OEBPS/cover.jpg", names)
                self.assertIn("OEBPS/images/frontispiece_01.jpg", names)
                for idx_num in range(1, len(woven_inserts) + 1):
                    self.assertIn(f"OEBPS/images/insert_{idx_num:02d}.jpg", names)

            # Also verify color illust-mode passes cleanly
            proc_color = ew.invoke_volume_publisher(
                manifest_path,
                action="release",
                illust_mode="color",
                publisher_script=pub_script,
            )
            self.assertEqual(proc_color.returncode, 0, proc_color.stderr)
            proc_verify = ew.invoke_volume_publisher(
                manifest_path,
                action="verify",
                publisher_script=pub_script,
            )
            self.assertEqual(proc_verify.returncode, 0, proc_verify.stderr)


if __name__ == "__main__":
    unittest.main()
