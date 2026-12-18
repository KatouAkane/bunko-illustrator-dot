from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "bunko-illustrate" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dna_compiler as dc  # noqa: E402


class TestRx9070XtGuardrails(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dna = json.loads((PLUGIN_ROOT / "schemas" / "visual_dna.example_book01.json").read_text(encoding="utf-8"))
        cls.illustrious_shot = dc.compile_shot_spec(
            cls.dna,
            shot_id="test_guard_illustrious",
            shot_type="character_sheet",
            character_ids=["hayakawa_sumino"],
            default_outfit="summer_uniform",
            style_mode="full_color",
            engine="illustrious",
        )
        cls.krea2_shot = dc.compile_shot_spec(
            cls.dna,
            shot_id="test_guard_krea2",
            shot_type="prop_sheet",
            prop_ids=["silver_halide_slr"],
            style_mode="full_color",
            engine="krea2",
        )

    def test_valid_illustrious_workflow_passes_guardrails(self) -> None:
        graph = dc.compile_comfy_workflow(self.illustrious_shot, upscale_model_name="4x-AnimeSharp.safetensors")
        diags = dc.validate_rx9070xt_guardrails(graph, arch="illustrious")
        self.assertEqual([d for d in diags if d.severity == "BLOCK"], [])

        vae_nodes = [n for n in graph.values() if n["class_type"] == "VAEDecodeTiled"]
        self.assertEqual(len(vae_nodes), 1)
        self.assertEqual(vae_nodes[0]["inputs"]["tile_size"], 512)
        self.assertEqual(vae_nodes[0]["inputs"]["overlap"], 64)

        latent_nodes = [n for n in graph.values() if n["class_type"] == "EmptyLatentImage"]
        self.assertEqual(latent_nodes[0]["inputs"]["batch_size"], 1)

    def test_valid_krea2_workflow_locks_cfg_1_and_zero_out(self) -> None:
        graph = dc.compile_comfy_workflow(self.krea2_shot)
        diags = dc.validate_rx9070xt_guardrails(graph, arch="krea2")
        self.assertEqual([d for d in diags if d.severity == "BLOCK"], [])

        samplers = [n for n in graph.values() if n["class_type"] == "KSampler"]
        self.assertEqual(len(samplers), 1)
        self.assertEqual(samplers[0]["inputs"]["cfg"], 1.0)
        self.assertTrue(any(n["class_type"] == "ConditioningZeroOut" for n in graph.values()))

    def test_redline1_blocks_bare_vaedecode_and_small_tile_size(self) -> None:
        base_graph = dc.compile_comfy_workflow(self.illustrious_shot)

        # Case A: bare untiled VAEDecode
        g_bare = copy.deepcopy(base_graph)
        for node in g_bare.values():
            if node["class_type"] == "VAEDecodeTiled":
                node["class_type"] = "VAEDecode"
        codes_a = {d.code for d in dc.validate_rx9070xt_guardrails(g_bare, arch="illustrious") if d.severity == "BLOCK"}
        self.assertIn("E_RX9070_VAE_TILE_UNSAFE", codes_a)

        # Case B: tile_size < 512 (256/48 HIP silent deadlock trigger)
        g_small = copy.deepcopy(base_graph)
        for node in g_small.values():
            if node["class_type"] == "VAEDecodeTiled":
                node["inputs"]["tile_size"] = 256
                node["inputs"]["overlap"] = 48
        codes_b = {d.code for d in dc.validate_rx9070xt_guardrails(g_small, arch="illustrious") if d.severity == "BLOCK"}
        self.assertIn("E_RX9070_VAE_TILE_UNSAFE", codes_b)

        # Case C: tile_size=512 but overlap != 64
        g_ov = copy.deepcopy(base_graph)
        for node in g_ov.values():
            if node["class_type"] == "VAEDecodeTiled":
                node["inputs"]["overlap"] = 32
        codes_c = {d.code for d in dc.validate_rx9070xt_guardrails(g_ov, arch="illustrious") if d.severity == "BLOCK"}
        self.assertIn("E_RX9070_VAE_TILE_UNSAFE", codes_c)

    def test_redline2_blocks_second_ksampler_and_latent_upscale(self) -> None:
        base_graph = dc.compile_comfy_workflow(self.illustrious_shot)

        # Case A: implicit second KSampler
        g_two = copy.deepcopy(base_graph)
        g_two["99"] = {"class_type": "KSampler", "inputs": {"cfg": 5.5, "steps": 12}}
        codes_a = {d.code for d in dc.validate_rx9070xt_guardrails(g_two, arch="illustrious") if d.severity == "BLOCK"}
        self.assertIn("E_RX9070_IMPLICIT_SECOND_SAMPLER", codes_a)

        # Case B: LatentUpscale
        g_lat = copy.deepcopy(base_graph)
        g_lat["98"] = {"class_type": "LatentUpscaleBy", "inputs": {"scale_by": 1.5}}
        codes_b = {d.code for d in dc.validate_rx9070xt_guardrails(g_lat, arch="illustrious") if d.severity == "BLOCK"}
        self.assertIn("E_RX9070_IMPLICIT_SECOND_SAMPLER", codes_b)

    def test_redline3_blocks_krea2_cfg_not_1_and_inpaint_deadlock(self) -> None:
        with self.assertRaises(dc.GuardrailBlockError) as ctx:
            dc.compile_comfy_workflow(self.krea2_shot, cfg=3.5)
        self.assertTrue(any(d.code == "E_KREA2_CFG_LOCKED" for d in ctx.exception.diagnostics))

        base_krea = dc.compile_comfy_workflow(self.krea2_shot)
        g_inp = copy.deepcopy(base_krea)
        g_inp["97"] = {"class_type": "VAEEncodeForInpaint", "inputs": {}}
        for node in g_inp.values():
            if node["class_type"] == "KSampler":
                node["inputs"]["cfg"] = 2.0
        codes = {
            d.code
            for d in dc.validate_rx9070xt_guardrails(g_inp, arch="krea2", has_inpaint_mask=True, mask_area_ratio=0.4)
            if d.severity == "BLOCK"
        }
        self.assertIn("E_KREA2_CFG_LARGE_MASK_DEADLOCK", codes)

    def test_blocks_batch_size_gt_1_and_cross_arch_mixing(self) -> None:
        base_graph = dc.compile_comfy_workflow(self.illustrious_shot)
        g_batch = copy.deepcopy(base_graph)
        for node in g_batch.values():
            if node["class_type"] == "EmptyLatentImage":
                node["inputs"]["batch_size"] = 2
        codes_b = {d.code for d in dc.validate_rx9070xt_guardrails(g_batch, arch="illustrious") if d.severity == "BLOCK"}
        self.assertIn("E_RX9070_BATCH_SIZE_UNSAFE", codes_b)

        g_mix = copy.deepcopy(base_graph)
        g_mix["96"] = {"class_type": "UNETLoader", "inputs": {"unet_name": "krea2_turbo_fp8_scaled.safetensors"}}
        codes_m = {d.code for d in dc.validate_rx9070xt_guardrails(g_mix, arch="illustrious") if d.severity == "BLOCK"}
        self.assertIn("E_ARCH_SLOT_MISMATCH", codes_m)

    def test_dsh_comfy_scratch_recipe_export_schema(self) -> None:
        for shot in (self.illustrious_shot, self.krea2_shot):
            recipe = dc.export_comfy_scratch_recipe(shot)
            self.assertEqual(recipe["schemaVersion"], 1)
            self.assertEqual(recipe["rootHatId"], "hat_1")
            self.assertEqual(recipe["gateMode"], "review_first")
            blocks = recipe["blocks"]
            self.assertIn("hat_1", blocks)
            self.assertIn("vae_1", blocks)
            self.assertEqual(blocks["vae_1"]["params"]["tileSize"], 512)
            self.assertEqual(blocks["vae_1"]["params"]["overlap"], 64)
            self.assertEqual(blocks["latent_1"]["params"]["batchSize"], 1)
            if shot.arch == "krea2":
                self.assertEqual(blocks["sampler_1"]["params"]["cfg"], 1.0)
                self.assertEqual(blocks["model_1"]["kind"], "model_krea2_loader")
            else:
                self.assertEqual(blocks["model_1"]["kind"], "model_illustrious_loader")
            self.assertIn("inpaint_dock_1", recipe["detachedRootIds"])
            self.assertEqual(blocks["inpaint_dock_1"]["kind"], "image_load_inpaint_mask")

    def test_dsh_comfy_scratch_real_ts_compiler_accepts_exported_recipes(self) -> None:
        compiler_js = PLUGIN_ROOT.parent / "dsh-plugin-comfy-scratch" / "dist" / "compiler" / "index.js"
        if not compiler_js.exists() or shutil.which("node") is None:
            self.skipTest("Sister dsh-plugin-comfy-scratch dist compiler or node not available")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            il_path = root / "il_recipe.json"
            k2_path = root / "k2_recipe.json"
            il_path.write_text(json.dumps(dc.export_comfy_scratch_recipe(self.illustrious_shot)), encoding="utf-8")
            k2_path.write_text(json.dumps(dc.export_comfy_scratch_recipe(self.krea2_shot)), encoding="utf-8")

            js_code = (
                "import fs from 'fs';\n"
                "import { pathToFileURL } from 'url';\n"
                "const mod = await import(pathToFileURL(process.argv[1]).href);\n"
                "for (const fp of process.argv.slice(2)) {\n"
                "  const ast = JSON.parse(fs.readFileSync(fp, 'utf8'));\n"
                "  const res = mod.compileWorkspaceAst(ast);\n"
                "  if (!res.ok || res.diagnostics.some(d => d.severity === 'BLOCK')) {\n"
                "    console.error(fp, JSON.stringify(res.diagnostics));\n"
                "    process.exit(1);\n"
                "  }\n"
                "}\n"
            )
            proc = subprocess.run(
                ["node", "--input-type=module", "-e", js_code, str(compiler_js), str(il_path), str(k2_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"comfy-scratch compiler rejected recipe: {proc.stderr}")


if __name__ == "__main__":
    unittest.main()
