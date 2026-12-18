"""Cross-application boundaries. Tests use synthetic files and a mocked local worker."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "bunko-illustrate" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from bunko_core import runner
from bunko_core.style_vault import load_art_profiles, style_tags
from sync_comfy_scratch_assets import discover_source, sync_assets

DICT = """export const DANBOORU_BILINGUAL_ENTRIES: Entry[] = [
  { en: 'cloud', zh: '云', category: 'sky', aliasesZh: ['白云'] },
];"""
PACKS = """export const SHARED_QWEN3VL_CLIP_ARTIFACT: CuratedModelArtifactFile = {
  filename: 'qwen3vl_4b_fp8_scaled.safetensors',
};
export const SHARED_QWEN_IMAGE_VAE_ARTIFACT: CuratedModelArtifactFile = {
  filename: 'qwen_image_vae.safetensors',
};
const RAW_PACKS: Pack[] = [
  {packId: 'qwen_edit', arch: 'qwen', category: 'model', titleZh: 'test {nested}',
   artifacts: [{name: 'quoted } inside string'}],
   canvasBinding: {arch: 'qwen', clipName: SHARED_QWEN3VL_CLIP_ARTIFACT.filename,
                   vaeName: SHARED_QWEN_IMAGE_VAE_ARTIFACT.filename, recommendedCfg: 2.5}},
  {packId: 'alt', arch: 'illustrious', canvasBinding: {ckptName: 'test.safetensors'}},
  {packId: 'no_binding', arch: 'universal'},
];"""


class IntegrationTests(unittest.TestCase):

    def test_comfy_iris_recipe_wire_compatibility(self):
        """Mirror the identical public-only literal consumed by Comfy Studio's real importer."""
        import hashlib
        from bunko_core.recipe_compiler import export_csrecipe
        from bunko_core.schema import CompiledShotSpec
        spec = CompiledShotSpec(
            shot_id="iris", book_id="demo", shot_type="cover", arch="illustrious",
            style_mode="full_color", tier="safe_720p", width=768, height=1024, seed=12345,
            positive_prompt="Iris, blue eyes", negative_prompt="text, watermark",
            positive_tags=[], negative_tags=[], character_ids=["iris"], prop_ids=[],
            locked_ref_images=["iris_character_sheet.png"], ref_weight=.7, palette_swatches={},
            v_prediction=True, prompt_b="soft daylight",
        )
        recipe = export_csrecipe(spec)
        # Normalize only the two timestamps. Preserve Python's native numeric representation.
        recipe["workspace"]["updatedAt"] = recipe["metadata"]["exportedAt"] = "2026-12-15T00:00:00.000Z"
        raw = json.dumps(recipe, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        with self.subTest(metric="sha256"):
            self.assertEqual(hashlib.sha256(raw).hexdigest(),
                             "8d033e4c43379d8444f3da61bddd37457345cd7b8d071bb2c46e25b7ca98938f")
        with self.subTest(metric="length"):
            self.assertEqual(len(raw), 3352)

    def test_dynamic_counts_aliases_and_static_artifacts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            shared = root / "src" / "shared"
            shared.mkdir(parents=True)
            dictionary, packs = shared / "danbooru-zh-dict.ts", shared / "model-packs.ts"
            dictionary.write_text(DICT, encoding="utf-8")
            packs.write_text(PACKS, encoding="utf-8")
            with patch.dict(os.environ, {"COMFY_SCRATCH_DIR": td}):
                self.assertEqual(discover_source(None), root.resolve())
            out = root / "out"
            tags, data = sync_assets(root, out)
            self.assertEqual(tags["entry_count"], 1)
            self.assertEqual(tags["entries"][0]["aliasesZh"], ["白云"])
            self.assertEqual((data["pack_count"], data["bound_pack_count"]), (3, 2))
            self.assertEqual(data["rx9070xt_defaults"]["illustrious_default_pack"], "alt")
            binding = data["packs"][0]["canvasBinding"]
            self.assertEqual(binding["clipName"], "qwen3vl_4b_fp8_scaled.safetensors")
            self.assertEqual(binding["vaeName"], "qwen_image_vae.safetensors")
            self.assertEqual(binding["recommendedCfg"], 2.5)
            for bad_dict, bad_packs in ((DICT, PACKS.replace("SHARED_QWEN_IMAGE_VAE_ARTIFACT.filename", "ABSENT.filename")),
                                        (DICT.replace("category:", "unrecognized:"), PACKS),
                                        (DICT, PACKS.replace("packId: 'alt'", "packId: 'qwen_edit'"))):
                dictionary.write_text(bad_dict, encoding="utf-8")
                packs.write_text(bad_packs, encoding="utf-8")
                with self.assertRaises(ValueError):
                    sync_assets(root, out)
                self.assertEqual(json.loads((out / "model_packs.json").read_bytes()), data)
                self.assertEqual(json.loads((out / "danbooru_zh_dict.json").read_bytes()), tags)

    def test_packaged_vault_and_independent_art_profiles(self):
        self.assertGreaterEqual(len(load_art_profiles()), 3)
        for key in ("S1", "S2", "S3", "H1", "H2", "H3", "H4", "SH_65_35", "DB_70_30"):
            self.assertTrue(style_tags(key).strip())

    @patch.object(runner, "_muse_worker")
    def test_peer_is_never_forced_to_unload(self, peer):
        low = {"devices": [{"vram_free": 7 * 1024**3}]}
        ok = {"devices": [{"vram_free": 8 * 1024**3}]}
        local = "http://127.0.0.1:8188"
        runner.assert_local_vram_available(local, ok)
        runner.assert_local_vram_available("https://remote.invalid:8188", low)
        peer.assert_not_called()
        peer.return_value = (200, {})
        with self.assertRaises(runner.ComfyRunnerError):
            runner.assert_local_vram_available(local, low)
        peer.assert_called_once_with()
        for result in ((409, {}), (200, {"freed": False}), TimeoutError("busy")):
            peer.reset_mock()
            peer.side_effect = [(200, {"free_if_idle": True}), result]
            with self.assertRaises(runner.ComfyRunnerError):
                runner.assert_local_vram_available(local, low)
            self.assertEqual(peer.call_args_list, [call(), call(free=True)])
        peer.side_effect = [(200, {"free_if_idle": True}), (200, {"freed": True})]
        runner.assert_local_vram_available(local, low)

    @patch.object(runner.http.client, "HTTPConnection")
    def test_only_fixed_loopback_no_redirects(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 409
        self.assertEqual(runner._muse_worker(free=True), (409, {}))
        connection.assert_called_once_with("127.0.0.1", 8019, timeout=.75)
        connection.return_value.request.assert_called_once_with(
            "POST", "/v1/free", body=b"{}", headers={"Content-Type": "application/json"})
        response.read.assert_not_called()
        response.close.assert_called_once_with()
        connection.return_value.close.assert_called_once_with()

    @patch.object(runner.http.client, "HTTPConnection")
    def test_peer_response_boundary_closes_resources(self, connection):
        peer = connection.return_value
        response = peer.getresponse.return_value
        response.status = 200
        payload = b'{"free_if_idle":true}'
        for padded_size in (65536, 65537):
            with self.subTest(size=padded_size):
                peer.reset_mock()
                response.read.return_value = payload.ljust(padded_size)
                if padded_size == 65536:
                    self.assertEqual(runner._muse_worker(), (200, {"free_if_idle": True}))
                else:
                    with patch.object(runner.json, "loads") as decode:
                        with self.assertRaisesRegex(ValueError, "exceeds size limit"):
                            runner._muse_worker()
                    decode.assert_not_called()
                response.read.assert_called_once_with(65537)
                response.close.assert_called_once_with()
                peer.close.assert_called_once_with()

    @patch.object(runner.http.client, "HTTPConnection")
    def test_peer_read_error_closes_resources(self, connection):
        peer = connection.return_value
        response = peer.getresponse.return_value
        response.status = 200
        response.read.side_effect = OSError("simulated read failure")
        with self.assertRaisesRegex(OSError, "simulated read failure"):
            runner._muse_worker()
        response.read.assert_called_once_with(65537)
        response.close.assert_called_once_with()
        peer.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
